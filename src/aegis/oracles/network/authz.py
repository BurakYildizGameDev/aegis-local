"""Yetkilendirme bulguları — TDD-1 §10, §14.5 (AUTHZ-IDOR-001/002, AUTHZ-NOAUTH-001), ADR 0008."""

from __future__ import annotations

from typing import ClassVar

from aegis.core.authz import AuthzCheck, AuthzIdentity, AuthzVerdict
from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE_CONFIRMED = "AUTHZ-IDOR-001"
RULE_LIKELY = "AUTHZ-IDOR-002"
RULE_NO_AUTH = "AUTHZ-NOAUTH-001"


class AuthzOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE_CONFIRMED, RULE_LIKELY, RULE_NO_AUTH)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "authz_check":
            return []
        candidate = candidate_for(AuthzCheck.model_validate(event.data), event.seq)
        return [candidate] if candidate is not None else []


def candidate_for(check: AuthzCheck, seq: int) -> FindingCandidate | None:
    endpoint = f"{check.method} {check.path_template}"
    request = f"`{check.method} {check.path[:200]}`"
    if check.verdict is AuthzVerdict.NO_AUTH:
        answer = check.answers[AuthzIdentity.ANONYMOUS]
        proof = _proof(answer.canary, answer.similarity)
        rule, cwe = RULE_NO_AUTH, "CWE-306"
        # Canary kimliksiz yanıttaysa verinin A'nın olduğu kesindir.
        confidence = Confidence.CONFIRMED if answer.canary else Confidence.LIKELY
        title = f"Kimlik doğrulama yok: {endpoint}"
        text = (
            f"{request} isteği kimlik bilgisi olmadan da başarılı oldu ({answer.status}) ve {proof}. "
            "Uygulama bu isteğe kimlik bilgisi ekliyor, sunucu ise denetlemiyor. Uç nokta bilerek herkese "
            "açıksa bu bulgu geçersizdir; değilse sunucuda oturum (ve gerekiyorsa rol) denetimi ekleyin."
        )
    elif check.verdict in {AuthzVerdict.IDOR_CONFIRMED, AuthzVerdict.IDOR_LIKELY}:
        answer = check.answers[AuthzIdentity.USER_B]
        proof = _proof(answer.canary, answer.similarity)
        certain = check.verdict is AuthzVerdict.IDOR_CONFIRMED
        rule, cwe = (RULE_CONFIRMED if certain else RULE_LIKELY), "CWE-639"
        confidence = Confidence.CONFIRMED if certain else Confidence.LIKELY
        title = f"Başka kullanıcının kaydına erişiliyor: {endpoint}"
        text = (
            f"A kullanıcısının kaydını gösteren {request} isteği B kullanıcısının kimliğiyle de başarılı "
            f"oldu ({answer.status}) ve {proof}. Sunucu kaydın sahibini denetlemiyor. Kayıt bilerek "
            "paylaşılıyorsa bu bulgu geçersizdir; değilse her istekte kaydın oturumdaki kullanıcıya ait "
            "olduğunu doğrulayın."
        )
    else:
        return None
    return FindingCandidate(
        rule_id=rule,
        title=title,
        category=FindingCategory.AUTHZ,
        confidence=confidence,
        fingerprint_key=f"{check.method}|{check.host}|{check.path_template}",
        description=text,
        related_seqs=(seq,),
        cwe=cwe,
        masvs="MASVS-AUTH-1",
        extra={"flow_id": check.source_flow_id, "similarity": answer.similarity, "canary": answer.canary},
    )


def _proof(canary: bool, similarity: float | None) -> str:
    if canary:
        return "yanıtta aracın A'nın hesabına yazdığı işaretli değer var"
    return f"yanıt A'nınkiyle %{(similarity or 0) * 100:.0f} aynı"
