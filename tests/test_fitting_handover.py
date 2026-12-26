import pytest

from apf.fitting_handover import FittingHold, assert_active_engine, handover_status


def test_handover_keeps_the_working_2d_engine_and_holds_generation():
    status = handover_status()
    assert status["activeEngine"] == "canvas-2d-v1"
    assert status["advancedEngine"] == "generative-vton-v1"
    assert status["advancedReady"] is False
    assert status["generationReported"] is False
    assert status["educationLedgerChanged"] is False
    assert status["sourcePresent"] is True
    assert status["specPresent"] is True
    assert assert_active_engine() == "canvas-2d-v1"
    with pytest.raises(FittingHold, match="GENERATIVE_ENGINE_HOLD"):
        assert_active_engine("generative-vton-v1")
