"""Sequence numbers and message routing, with frames built by hand.

Protocol 3.4 / 3.5 devices number the messages they send with their own
counter. These tests feed such frames to the real dispatcher. They stand in for
a device: none of this has been run against real 3.5 hardware.
"""
import asyncio
import struct
from unittest.mock import MagicMock

import pytest

from custom_components.localtuya import pytuya
from custom_components.localtuya.pytuya import TuyaMessage

from .test_pytuya_framing import KEY, device_frame_55aa, device_frame_6699


class Listener(pytuya.TuyaListener):
    """Record what the protocol tells the device object."""

    def __init__(self):
        self.updates = []

    def status_updated(self, status):
        self.updates.append(dict(status))

    def disconnected(self):
        pass


def make_protocol(version):
    """Return a protocol with a fake socket, past the session key step."""
    listener = Listener()
    protocol = pytuya.TuyaProtocol("dev", KEY.decode(), version, False, None, listener)
    protocol.transport = MagicMock()
    # pretend a session key was negotiated, so exchange() goes straight to sending
    protocol.real_local_key = b"another-key-0000"
    return protocol, listener


def sent_seqnos(protocol):
    """Return the sequence numbers of the frames written to the socket."""
    seqnos = []
    for call in protocol.transport.write.call_args_list:
        frame = call.args[0]
        if frame[:4] == b"\x00\x00\x66\x99":
            seqnos.append(struct.unpack(">IHIII", frame[:18])[2])
        else:
            seqnos.append(struct.unpack(">4I", frame[:16])[1])
    return seqnos


async def start(coro):
    """Start an exchange and let it get as far as waiting for its reply."""
    task = asyncio.get_running_loop().create_task(coro)
    await asyncio.sleep(0)
    return task


async def test_35_heartbeat_reply_moves_our_number_past_the_devices():
    protocol, _ = make_protocol(3.5)
    protocol.seqno = 3
    beat = await start(protocol.heartbeat())
    assert sent_seqnos(protocol) == [3] and protocol.seqno == 4

    # the device answers with its own counter, which is ahead of ours
    protocol.data_received(device_frame_6699(7, pytuya.HEART_BEAT, b""))
    assert await asyncio.wait_for(beat, 1) is None
    assert protocol.seqno == 8

    # the next command goes out, and is answered, on the device's next number
    command = await start(protocol.set_dp(True, 1))
    assert sent_seqnos(protocol)[-1] == 8
    protocol.data_received(device_frame_6699(8, pytuya.CONTROL_NEW, b""))
    assert await asyncio.wait_for(command, 1) is None


async def test_without_the_reply_the_command_would_have_waited_on_a_stale_number():
    """The failure the fix is for: the ACK arrives on a number nobody waits on."""
    protocol, _ = make_protocol(3.5)
    protocol.seqno = 4  # where a heartbeat used to leave us
    command = await start(protocol.set_dp(True, 1))
    protocol.data_received(device_frame_6699(8, pytuya.CONTROL_NEW, b""))
    await asyncio.sleep(0)
    assert not command.done()  # it would sit here until the 5 s timeout
    # the unanswered ACK still moves us on, so the following command is in step
    assert protocol.seqno == 9
    command.cancel()


@pytest.mark.parametrize("reply_seqno", [0, 2, 3])
async def test_a_heartbeat_reply_never_moves_our_number_back(reply_seqno):
    protocol, _ = make_protocol(3.5)
    protocol.seqno = 3
    beat = await start(protocol.heartbeat())
    protocol.data_received(device_frame_6699(reply_seqno, pytuya.HEART_BEAT, b""))
    await asyncio.wait_for(beat, 1)
    assert protocol.seqno == 4


async def test_33_device_that_echoes_our_numbers_is_unchanged():
    protocol, _ = make_protocol(3.3)
    protocol.seqno = 10
    beat = await start(protocol.heartbeat())
    protocol.data_received(device_frame_55aa(10, pytuya.HEART_BEAT, b""))
    await asyncio.wait_for(beat, 1)
    assert protocol.seqno == 11

    command = await start(protocol.set_dp(True, 1))
    assert sent_seqnos(protocol) == [10, 11]
    protocol.data_received(device_frame_55aa(11, pytuya.CONTROL, b""))
    assert await asyncio.wait_for(command, 1) is None
    assert protocol.seqno == 12


async def test_a_heartbeat_reply_on_a_pending_commands_number_goes_to_the_heartbeat():
    protocol, _ = make_protocol(3.5)
    protocol.seqno = 5
    command = await start(protocol.set_dp(True, 1))  # waits on 5
    beat = await start(protocol.heartbeat())  # sent as 6
    protocol.data_received(device_frame_6699(5, pytuya.HEART_BEAT, b""))
    assert await asyncio.wait_for(beat, 1) is None
    await asyncio.sleep(0)
    assert not command.done()
    protocol.data_received(device_frame_6699(5, pytuya.CONTROL_NEW, b""))
    assert await asyncio.wait_for(command, 1) is None


async def test_a_status_report_on_a_pending_commands_number_still_updates_state():
    protocol, listener = make_protocol(3.5)
    protocol.seqno = 5
    command = await start(protocol.set_dp(True, 1))  # waits on 5
    protocol.data_received(device_frame_6699(5, pytuya.STATUS, b'{"dps":{"1":true}}'))
    await asyncio.wait_for(command, 1)
    assert listener.updates == [{"1": True}]
    assert protocol.dps_cache == {"1": True}
    assert protocol.seqno == 6  # not stepped back onto the number just used


async def test_an_ordinary_status_report_is_delivered_once():
    protocol, listener = make_protocol(3.5)
    protocol.seqno = 5
    protocol.data_received(device_frame_6699(9, pytuya.STATUS, b'{"dps":{"20":false}}'))
    assert listener.updates == [{"20": False}]
    assert protocol.seqno == 10


async def test_33_status_report_and_reply_routing_is_as_before():
    protocol, listener = make_protocol(3.3)
    cipher = pytuya.AESCipher(KEY)
    body = b"3.3" + b"\x00" * 12 + cipher.encrypt(b'{"dps":{"1":false}}', False)
    protocol.data_received(device_frame_55aa(0, pytuya.STATUS, body))
    assert listener.updates == [{"1": False}]
    assert protocol.seqno == 1

    query = await start(protocol.status())
    reply = cipher.encrypt(b'{"dps":{"1":true,"2":5}}', False)
    protocol.data_received(device_frame_55aa(1, pytuya.DP_QUERY, reply))
    assert await asyncio.wait_for(query, 1) == {"1": True, "2": 5}
    assert listener.updates == [{"1": False}]  # a query reply is not a report
