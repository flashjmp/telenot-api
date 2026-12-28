from telenot_api.protocol import GMSProfile


def test_reporting_area_pattern():
    profile = GMSProfile()
    message = "6860606873025424000500020aabbcc16"
    assert profile.classify_hex_message(message) == "reporting_areas"


def test_reporting_group_pattern():
    profile = GMSProfile()
    message = "689393687302872400000001aabbcc16"
    assert profile.classify_hex_message(message) == "reporting_groups"


def test_unknown_message():
    assert GMSProfile().classify_hex_message("deadbeef") == "unknown"
