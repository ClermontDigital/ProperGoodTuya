"""Packing, unpacking and buffering of 55AA and 6699 frames."""
import struct

import pytest

from custom_components.localtuya import pytuya
from custom_components.localtuya.pytuya import (
    DecodeError,
    GCMCipher,
    MessageDispatcher,
    TuyaMessage,
)

KEY = b"0123456789abcdef"


def device_frame_55aa(seqno, cmd, payload, retcode=0, hmac_key=None):
    """Build a frame as a device sends it: with a return code before the payload."""
    return pytuya.pack_message(
        TuyaMessage(seqno, cmd, 0, struct.pack(">I", retcode) + payload, 0, True),
        hmac_key=hmac_key,
    )


def device_frame_6699(seqno, cmd, payload, retcode=0, key=KEY):
    """Build a 6699 frame as a device sends it: return code inside the plaintext."""
    return pytuya.pack_message_6699(
        TuyaMessage(seqno, cmd, 0, struct.pack(">I", retcode) + payload, 0, True), key
    )


def dispatcher(version=3.3, listener=None):
    """Return a dispatcher that records what it dispatches."""
    got = []
    disp = MessageDispatcher("dev", listener or got.append, version, KEY, False)
    disp._dispatch = got.append
    return disp, got


def test_55aa_pack_layout():
    frame = pytuya.pack_message(TuyaMessage(7, pytuya.DP_QUERY, 0, b"hello", 0, True))
    prefix, seqno, cmd, length = struct.unpack(">4I", frame[:16])
    assert prefix == 0x000055AA and seqno == 7 and cmd == pytuya.DP_QUERY
    # length counts payload + crc + suffix
    assert length == len(b"hello") + 8 and len(frame) == 16 + length
    assert frame[-4:] == b"\x00\x00\xaa\x55"


def test_55aa_round_trip_crc():
    frame = device_frame_55aa(3, pytuya.STATUS, b'{"dps":{"1":true}}')
    msg = pytuya.unpack_message(frame)
    assert (msg.seqno, msg.cmd, msg.retcode) == (3, pytuya.STATUS, 0)
    assert msg.payload == b'{"dps":{"1":true}}' and msg.crc_good


def test_55aa_round_trip_hmac_for_34():
    frame = device_frame_55aa(9, pytuya.STATUS, b"x" * 32, hmac_key=KEY)
    msg = pytuya.unpack_message(frame, hmac_key=KEY)
    assert msg.payload == b"x" * 32 and msg.crc_good
    assert len(frame) == 16 + 4 + 32 + 32 + 4


def test_55aa_bad_crc_is_flagged_not_raised():
    frame = bytearray(device_frame_55aa(3, pytuya.STATUS, b"payload"))
    frame[21] ^= 0xFF
    disp, _ = dispatcher()
    assert not pytuya.unpack_message(bytes(frame), logger=disp).crc_good


def test_55aa_header_rejects_wrong_prefix_and_huge_length():
    with pytest.raises(DecodeError):
        pytuya.parse_header(b"\x00\x00\x12\x34" + b"\x00" * 12)
    with pytest.raises(DecodeError):
        pytuya.parse_header(struct.pack(">4I", 0x000055AA, 1, 8, 5000))
    with pytest.raises(DecodeError):
        pytuya.parse_header(b"\x00\x00\x55\xaa")


def test_55aa_frame_fed_one_byte_at_a_time_dispatches_once():
    frame = device_frame_55aa(4, pytuya.STATUS, b'{"dps":{"1":false}}')
    disp, got = dispatcher()
    for i in range(len(frame)):
        disp.add_data(frame[i : i + 1])
        assert len(got) == (1 if i == len(frame) - 1 else 0)
    assert got[0].payload == b'{"dps":{"1":false}}' and disp.buffer == b""


def test_55aa_two_frames_in_one_read_and_a_split_tail():
    one = device_frame_55aa(1, pytuya.STATUS, b"first")
    two = device_frame_55aa(2, pytuya.STATUS, b"second")
    disp, got = dispatcher()
    disp.add_data(one + two[:10])
    assert [m.payload for m in got] == [b"first"]
    disp.add_data(two[10:])
    assert [m.payload for m in got] == [b"first", b"second"] and disp.buffer == b""


def test_garbage_before_a_frame_is_skipped():
    frame = device_frame_55aa(1, pytuya.STATUS, b"ok")
    disp, got = dispatcher()
    disp.add_data(b"\x01\x02\x03\x04\x05" + frame)
    assert [m.payload for m in got] == [b"ok"]


def test_6699_pack_layout():
    frame = pytuya.pack_message_6699(TuyaMessage(5, pytuya.DP_QUERY_NEW, 0, b"abc", 0, True), KEY)
    prefix, pad, seqno, cmd, length = struct.unpack(">IHIII", frame[:18])
    assert prefix == 0x00006699 and pad == 0 and seqno == 5 and cmd == pytuya.DP_QUERY_NEW
    # length counts iv + ciphertext + tag; the suffix is outside it
    assert length == 12 + 3 + 16 and len(frame) == 18 + length + 4
    assert frame[-4:] == b"\x00\x00\x99\x66"
    # the header after the prefix is authenticated, the body decrypts with the key
    plain = GCMCipher(KEY).decrypt(frame[30:-20], frame[18:30], frame[-20:-4], frame[4:18])
    assert plain == b"abc"


def test_6699_device_frame_unpacks_and_strips_the_return_code():
    frame = device_frame_6699(11, pytuya.STATUS, b'{"dps":{"20":true}}', retcode=0)
    msg = pytuya.unpack_message_6699(frame, KEY)
    assert (msg.seqno, msg.cmd, msg.retcode) == (11, pytuya.STATUS, 0)
    assert msg.payload == b'{"dps":{"20":true}}' and msg.crc_good


def test_6699_wrong_key_is_flagged_not_raised():
    frame = device_frame_6699(11, pytuya.STATUS, b"secret")
    msg = pytuya.unpack_message_6699(frame, b"fedcba9876543210")
    assert not msg.crc_good and msg.payload == b""


def test_6699_partial_frame_raises_when_unpacked_directly():
    frame = device_frame_6699(11, pytuya.STATUS, b"secret")
    with pytest.raises(DecodeError):
        pytuya.unpack_message_6699(frame[:-1], KEY)
    with pytest.raises(DecodeError):
        pytuya.parse_header_6699(frame[:10])


def test_6699_frame_fed_one_byte_at_a_time_dispatches_once():
    frame = device_frame_6699(12, pytuya.STATUS, b'{"dps":{"20":false}}')
    disp, got = dispatcher(3.5)
    for i in range(len(frame)):
        disp.add_data(frame[i : i + 1])
        assert len(got) == (1 if i == len(frame) - 1 else 0)
    assert got[0].payload == b'{"dps":{"20":false}}' and disp.buffer == b""


def test_mixed_6699_frames_back_to_back():
    one = device_frame_6699(1, pytuya.STATUS, b"first")
    two = device_frame_6699(2, pytuya.HEART_BEAT, b"")
    disp, got = dispatcher(3.5)
    disp.add_data(one + two)
    assert [(m.seqno, m.cmd) for m in got] == [(1, pytuya.STATUS), (2, pytuya.HEART_BEAT)]
