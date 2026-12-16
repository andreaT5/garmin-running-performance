from datetime import UTC, datetime

import pytest

from app.analytics.tcx import TcxParseError, parse_tcx
from tests.utils.tcx import make_tcx


def test_parse_basic_activity() -> None:
    start = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
    data = make_tcx(start=start, laps=[(600, 3.0), (300, 4.0)])
    activities = parse_tcx(data)
    assert len(activities) == 1
    a = activities[0]
    assert a.sport == "Running"
    assert a.device == "Synthetic Watch"
    assert a.start_time == start
    assert a.n_points == 900
    assert len(a.laps) == 2
    assert a.laps[0].first_point == 0 and a.laps[0].last_point == 600
    assert a.laps[1].first_point == 600 and a.laps[1].last_point == 900
    # Garmin RunCadence is per leg: converted to steps/min
    assert a.cadence_spm[0] == 170
    assert a.speed_mps[-1] == pytest.approx(4.0)
    assert a.power_w[0] == pytest.approx(270)
    assert a.latitude[0] is not None


def test_parse_is_namespace_prefix_agnostic() -> None:
    data = make_tcx(laps=[(120, 3.0)], ext_prefix="x")
    a = parse_tcx(data)[0]
    assert a.speed_mps[10] == pytest.approx(3.0)
    assert a.cadence_spm[10] == 170


def test_parse_without_optional_channels() -> None:
    data = make_tcx(laps=[(120, 3.0)], with_gps=False, with_power=False)
    a = parse_tcx(data)[0]
    assert all(v is None for v in a.latitude)
    assert all(v is None for v in a.power_w)


def test_parse_drops_duplicate_timestamps() -> None:
    data = make_tcx(laps=[(60, 3.0)]).decode()
    first_tp_start = data.index("<Trackpoint>")
    first_tp_end = data.index("</Trackpoint>") + len("</Trackpoint>")
    duplicated = (
        data[:first_tp_end] + data[first_tp_start:first_tp_end] + data[first_tp_end:]
    )
    a = parse_tcx(duplicated.encode())[0]
    assert a.n_points == 60


def test_parse_rejects_invalid_documents() -> None:
    with pytest.raises(TcxParseError):
        parse_tcx(b"not xml at all")
    with pytest.raises(TcxParseError):
        parse_tcx(b"<?xml version='1.0'?><gpx></gpx>")
    with pytest.raises(TcxParseError):
        parse_tcx(
            b"<TrainingCenterDatabase xmlns='http://www.garmin.com/xmlschemas/"
            b"TrainingCenterDatabase/v2'><Activities/></TrainingCenterDatabase>"
        )


def test_parse_blocks_entity_expansion() -> None:
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>
<TrainingCenterDatabase>&lol2;</TrainingCenterDatabase>"""
    with pytest.raises(TcxParseError):
        parse_tcx(bomb)
