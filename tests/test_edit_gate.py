import unittest
from datetime import datetime, timezone
from hashlib import sha256

from apf.edit_gate import accept_edit, legacy_flag_accepts
from apf.reflective_learning import (
    ArkaonReflectiveLearning,
    Decision,
    ExternalObservation,
    Metric,
    ReflectionRejected,
    SelfAssessment,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
GRANT = "a" * 64


def digest(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


class EditGateTests(unittest.TestCase):
    def test_flag_bypass_stays_recorded_and_the_grant_gate_rejects_it(self):
        request = {"operator_approved": True}
        self.assertTrue(legacy_flag_accepts(request))
        with self.assertRaises(PermissionError):
            accept_edit(request, {GRANT})
        self.assertEqual(accept_edit({"grant_digest": GRANT}, {GRANT})["source_was_replaced"], False)
        learning = ArkaonReflectiveLearning()
        learning.observe("ledger-005-grant", ExternalObservation(
            "obs-ledger-005",
            digest("3147bde-approval-bypass"),
            "로컬 승인 저장",
            "댓글의 승인 표시가 실행 권한으로 쓰임",
            "저장소에 있는 승인 해시만 통과",
            True,
        ))
        learning.assess_self("ledger-005-grant", SelfAssessment(
            "ARKAON",
            "요청 플래그로 편집을 허용",
            "거부된 실패를 지우지 않음",
            "플래그와 실제 승인을 구분하지 못함",
            "권한 확인이 요청 본문에 있음",
            "확인되지 않은 편집이 원본에 닿을 수 있음",
            ("자동승인 금지",),
        ))
        learning.propose_hypothesis(
            "ledger-005-grant",
            hypothesis="저장된 승인 해시가 있을 때만 편집을 받는다",
            synthetic_test_plan=("플래그만 있는 요청은 거절", "저장된 해시는 통과"),
        )
        learning.record_shadow("ledger-005-grant", (Metric("unauthorized_accepts", 1, 0, False),))
        learning.eternian_review("ledger-005-grant", review_digest=digest("review-ledger-005"))
        learning.operator_decide(
            "ledger-005-grant",
            decision=Decision.REGRESSION,
            decision_digest=digest("operator-ledger-005"),
        )
        lesson = learning.record_lesson(
            "ledger-005-grant",
            lesson_id="lesson-grant-is-not-a-flag",
            principle="요청 안의 승인 표시는 편집 권한이 아니다",
            reusable_pattern="편집 전에 로컬 저장소의 승인 해시를 확인한다",
            failure_or_rejection_reason="operator_approved 플래그만으로 통과하던 경로를 실패로 보존한다",
            now=NOW,
        )
        self.assertEqual(lesson.outcome, Decision.REGRESSION)
        self.assertEqual(learning.lessons()[0].lesson_id, "lesson-grant-is-not-a-flag")
        with self.assertRaises(ReflectionRejected):
            learning.delete_lesson("lesson-grant-is-not-a-flag")


if __name__ == "__main__":
    unittest.main()
