from telenot_api.models import SecurityArea, ReportingArea, ReportingPoint, SystemState

def test_security_area_model_has_openhab_status_fields():
    area = SecurityArea(address="01")
    assert area.disarmed is None
    assert area.internally_armed is None
    assert area.alarm is None
    assert area.ready_to_arm_externally is None

def test_mb_mp_and_ema_models():
    assert ReportingArea(address="2").contact_mb is None
    assert ReportingPoint(address="3").contact is None
    assert SystemState().intrusion.set_clear is None
