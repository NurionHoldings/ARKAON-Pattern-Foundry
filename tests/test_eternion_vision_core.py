from apf.eternion_vision_core import Observation, State, advise


def test_all_states_are_inert():
    previous = Observation(1, 2, 3, True)
    for state in State:
        result = advise(previous, Observation(1, 2, 3, True, state))
        assert result["execution_allowed"] is False
        assert result["input_allowed"] is False


def test_focus_and_identity_fail_closed():
    previous = Observation(1, 2, 3, True)
    for current in (Observation(1, 2, 4, True, State.COMPLETE),
                    Observation(1, 2, 3, False, State.COMPLETE)):
        assert advise(previous, current)["reason"] == "IDENTITY_OR_FOCUS_UNCONFIRMED"


def test_approval_is_not_action():
    previous = Observation(1, 2, 3, True)
    assert advise(previous, Observation(1, 2, 3, True, State.APPROVAL))["reason"] == "OPERATOR_APPROVAL_REQUIRED"


def test_completion_requests_verification():
    previous = Observation(1, 2, 3, True)
    assert advise(previous, Observation(1, 2, 3, True, State.COMPLETE))["reason"] == "REQUEST_INDEPENDENT_VERIFICATION"
