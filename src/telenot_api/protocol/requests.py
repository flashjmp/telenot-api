"""The only three frames that monitoring and discovery transmit.

All are copied from the SmartHome/J openHAB binding 4.3.x (TelenotCommand.java):
an acknowledgement and two read requests. State-changing commands are
in ``commands.py`` and are off by default.
"""
from .records import ACK_BODY, DATA_HEADER
from .stream import build_frame

# The panel polls again at once while it has more telegrams to deliver, and ignores
# a request or command sent then. After its last telegram it pauses about 3 s.
IDLE_BEFORE_SENDING = 2.0

INPUT_ADDRESSES = range(0x0000, 0x0500)
REPORTING_AREA_ADDRESSES = range(0x0570, 0x05F0)

ACK = build_frame(ACK_BODY)
USED_POINTS_REQUEST = build_frame(DATA_HEADER + bytes.fromhex("05 10 00 00 00 71 24"))


def point_info_request(address: int) -> bytes:
    """Read request for one point's configured name.

    Limited to the address ranges for which openHAB sends this request.
    """
    if address not in INPUT_ADDRESSES and address not in REPORTING_AREA_ADDRESSES:
        raise ValueError(f"no verified info request for address 0x{address:04x}")
    return build_frame(
        DATA_HEADER + b"\x05\x10\x00" + address.to_bytes(2) + b"\x73\x0c"
    )
