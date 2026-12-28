"""Class to perform requests to Tuya Cloud APIs."""
import functools
import hashlib
import hmac
import json
import logging
import time

import requests

_LOGGER = logging.getLogger(__name__)

# Without a timeout a half-open socket to Tuya's cloud hangs indefinitely, which
# stalls async_setup_entry or permanently wedges a device's connect task.
CLOUD_TIMEOUT = 15

# "token invalid" / "token expired" answers: get a new token and ask again.
TOKEN_ERROR_CODES = (1010, 1011)


# Signature algorithm.
def calc_sign(msg, key):
    """Calculate signature for request."""
    sign = (
        hmac.new(
            msg=bytes(msg, "latin-1"),
            key=bytes(key, "latin-1"),
            digestmod=hashlib.sha256,
        )
        .hexdigest()
        .upper()
    )
    return sign


class TuyaCloudApi:
    """Class to send API calls."""

    def __init__(self, hass, region_code, client_id, secret, user_id):
        """Initialize the class."""
        self._hass = hass
        self._base_url = f"https://openapi.tuya{region_code}.com"
        self._client_id = client_id
        self._secret = secret
        self._user_id = user_id
        self._access_token = ""
        self.device_list = {}
        # device id -> {dp id (str) -> what the cloud knows about that DP}
        self.dps_data = {}

    @property
    def configured(self):
        """Return whether cloud credentials were given."""
        return bool(self._client_id and self._secret)

    def generate_payload(self, method, timestamp, url, headers, body=None):
        """Generate signed payload for requests."""
        payload = self._client_id + self._access_token + timestamp

        payload += method + "\n"
        # Content-SHA256
        payload += hashlib.sha256(bytes((body or "").encode("utf-8"))).hexdigest()
        payload += (
            "\n"
            + "".join(
                [
                    "%s:%s\n" % (key, headers[key])  # Headers
                    for key in headers.get("Signature-Headers", "").split(":")
                    if key in headers
                ]
            )
            + "\n/"
            + url.split("//", 1)[-1].split("/", 1)[-1]  # Url
        )
        # _LOGGER.debug("PAYLOAD: %s", payload)
        return payload

    async def async_make_request(self, method, url, body=None, headers={}):
        """Perform requests."""
        timestamp = str(int(time.time() * 1000))
        payload = self.generate_payload(method, timestamp, url, headers, body)
        default_par = {
            "client_id": self._client_id,
            "access_token": self._access_token,
            "sign": calc_sign(payload, self._secret),
            "t": timestamp,
            "sign_method": "HMAC-SHA256",
        }
        full_url = self._base_url + url
        # _LOGGER.debug("\n" + method + ": [%s]", full_url)

        if method == "GET":
            func = functools.partial(
                requests.get,
                full_url,
                headers=dict(default_par, **headers),
                timeout=CLOUD_TIMEOUT,
            )
        elif method == "POST":
            func = functools.partial(
                requests.post,
                full_url,
                headers=dict(default_par, **headers),
                data=json.dumps(body),
                timeout=CLOUD_TIMEOUT,
            )
            # _LOGGER.debug("BODY: [%s]", body)
        elif method == "PUT":
            func = functools.partial(
                requests.put,
                full_url,
                headers=dict(default_par, **headers),
                data=json.dumps(body),
                timeout=CLOUD_TIMEOUT,
            )

        resp = await self._hass.async_add_executor_job(func)
        # r = json.dumps(r.json(), indent=2, ensure_ascii=False) # Beautify the format
        return resp

    async def async_get_access_token(self):
        """Obtain a valid access token."""
        try:
            resp = await self.async_make_request("GET", "/v1.0/token?grant_type=1")
            if not resp.ok:
                return "Request failed, status " + str(resp.status_code)
            r_json = resp.json()
        except (requests.exceptions.RequestException, ValueError) as ex:
            # Timeouts are not ConnectionErrors; left uncaught they failed the
            # whole config entry set-up or killed a device's connect task.
            return "Request failed, status " + type(ex).__name__

        if not r_json["success"]:
            return f"Error {r_json['code']}: {r_json['msg']}"

        self._access_token = r_json["result"]["access_token"]
        return "ok"

    async def async_get_devices_list(self):
        """Obtain the list of devices associated to a user."""
        try:
            resp = await self.async_make_request(
                "GET", url=f"/v1.0/users/{self._user_id}/devices"
            )
            if not resp.ok:
                return "Request failed, status " + str(resp.status_code)
            r_json = resp.json()
        except (requests.exceptions.RequestException, ValueError) as ex:
            return "Request failed, status " + type(ex).__name__

        if not r_json["success"]:
            # _LOGGER.debug(
            #     "Request failed, reply is %s",
            #     json.dumps(r_json, indent=2, ensure_ascii=False)
            # )
            return f"Error {r_json['code']}: {r_json['msg']}"

        self.device_list = {dev["id"]: dev for dev in r_json["result"]}
        # _LOGGER.debug("DEV_LIST: %s", self.device_list)

        return "ok"

    async def _async_get_result(self, url):
        """GET a cloud API url and return its result, or None if that failed.

        Never raises. The access token lasts about two hours, so a rejected
        token is renewed once and the request repeated.
        """
        for attempt in (1, 2):
            try:
                resp = await self.async_make_request("GET", url=url)
                if not resp.ok:
                    _LOGGER.debug("Cloud request %s failed: %s", url, resp.status_code)
                    return None
                r_json = resp.json()
            except (requests.exceptions.RequestException, ValueError) as ex:
                _LOGGER.debug("Cloud request %s failed: %s", url, type(ex).__name__)
                return None

            if r_json.get("success"):
                return r_json.get("result")

            _LOGGER.debug(
                "Cloud request %s refused: %s %s",
                url,
                r_json.get("code"),
                r_json.get("msg"),
            )
            if attempt == 1 and r_json.get("code") in TOKEN_ERROR_CODES:
                if await self.async_get_access_token() == "ok":
                    continue
            return None
        return None

    async def async_get_device_dps_data(self, device_id):
        """Return what the cloud knows about a device's DPs, keyed by DP id.

        Each value has at least "code" (the Tuya name of the DP, such as
        temp_set) and, where the cloud gave them, "value", "type", "accessMode"
        and "values" (the range or options, as JSON text). Returns {} without
        credentials or on any error, and never raises.

        The three endpoints and the way they are merged follow
        xZetsubou/hass-localtuya (core/cloud_api.py, GPL-3.0): the shadow
        properties and the thing model both carry the DP id; the older
        specifications endpoint only adds details where it has one.
        """
        if not self.configured:
            return {}
        if device_id in self.dps_data:
            return self.dps_data[device_id]

        if not self._access_token and await self.async_get_access_token() != "ok":
            return {}

        data = {}

        properties = await self._async_get_result(
            f"/v2.0/cloud/thing/{device_id}/shadow/properties"
        )
        try:
            for prop in (properties or {}).get("properties") or []:
                if prop.get("dp_id") is not None and prop.get("code"):
                    data[str(prop["dp_id"])] = dict(prop)
        except (AttributeError, TypeError, KeyError):
            _LOGGER.debug("Unexpected shadow properties for %s", device_id)

        specs = await self._async_get_result(f"/v1.1/devices/{device_id}/specifications")
        try:
            for group in ("functions", "status"):
                for func in (specs or {}).get(group) or []:
                    if func.get("dp_id") is None or not func.get("code"):
                        continue
                    data.setdefault(str(func["dp_id"]), {}).update(func)
        except (AttributeError, TypeError, KeyError):
            _LOGGER.debug("Unexpected specifications for %s", device_id)

        model = await self._async_get_result(f"/v2.0/cloud/thing/{device_id}/model")
        try:
            services = json.loads((model or {}).get("model") or "{}").get("services")
            for service in services or []:
                for prop in service.get("properties") or []:
                    if prop.get("abilityId") is None or not prop.get("code"):
                        continue
                    entry = data.setdefault(str(prop["abilityId"]), {})
                    entry.setdefault("code", prop["code"])
                    entry["accessMode"] = prop.get("accessMode")
                    entry["values"] = json.dumps(prop.get("typeSpec") or {})
                    if prop.get("name"):
                        entry.setdefault("name", prop["name"])
        except (AttributeError, TypeError, KeyError, ValueError):
            _LOGGER.debug("Unexpected thing model for %s", device_id)

        if data:
            self.dps_data[device_id] = data
        return data

    async def async_get_dp_codes(self, device_id):
        """Return {dp id (str): Tuya code} for a device, {} if unknown."""
        data = await self.async_get_device_dps_data(device_id)
        return {dp: info["code"] for dp, info in data.items() if info.get("code")}
