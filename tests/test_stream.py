from telenot_api.protocol import GMSStreamDecoder


def make_frame(length_byte: int, kind: int, data_offset: int, value: int) -> bytes:
    frame = bytearray(length_byte + 6)
    frame[0:4] = bytes((0x68, length_byte, length_byte, 0x68))
    frame[6] = kind
    frame[data_offset] = value
    frame[-2] = 0
    frame[-1] = 0x16
    return bytes(frame)


def test_stream_decoder_handles_fragmented_and_coalesced_frames():
    decoder = GMSStreamDecoder()
    first = make_frame(0x2E, 0x22, 12, 0xDA)
    second = make_frame(0x3E, 0x32, 26, 0xDA)
    assert decoder.feed(first[:7]) == []
    result = decoder.feed(first[7:] + second)
    assert [frame.kind for frame in result] == ["groups", "areas"]
    assert decoder.buffered_bytes == 0
