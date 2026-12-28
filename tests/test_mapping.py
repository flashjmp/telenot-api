from example import MAPPING

from telenot_api.protocol import GMSFrame, GMSProfile


def make_frame(length_byte: int, kind: int, offset: int, value: int) -> GMSFrame:
    frame = bytearray(length_byte + 6)
    frame[:4] = bytes((0x68, length_byte, length_byte, 0x68))
    frame[6] = kind
    frame[offset] = value
    frame[-1] = 0x16
    return GMSFrame(bytes(frame))


def test_example_mapping():
    group = next(group for group in MAPPING if group.key == "MELDEBEREICHE")
    assert group.offset == 10
    assert [(p.hex, p.name, p.inverted) for p in group.positions[:4]] == [
        (0x80, "Haustür Riegel", True),
        (0x81, "Haustür Kontakt", True),
        (0x82, "Keller Riegel", True),
        (0x83, "Keller Kontakt", True),
    ]


def test_meldebereich_bit_addresses_decode_and_invert():
    profile = GMSProfile(MAPPING)
    frame = make_frame(0x3E, 0x32, 26, 0xDA)
    updates = {item["name"]: item for item in profile.decode_frame(frame)}
    # 0x82 is bit 2 and 0x83 is bit 3 in byte offset 26.
    assert updates["Keller Riegel"]["raw"] is False
    assert updates["Keller Riegel"]["state"] is True
    assert updates["Keller Kontakt"]["raw"] is True
    assert updates["Keller Kontakt"]["state"] is False


def test_meldegruppen_use_offset_12_and_bit_addressing():
    profile = GMSProfile(MAPPING)
    frame = make_frame(0x2E, 0x22, 12, 0xDA)
    updates = {item["name"]: item for item in profile.decode_frame(frame)}
    assert updates["Keller Riegel"]["state"] is True
    assert updates["Keller Kontakt"]["state"] is False
