from app import escalation, security


def test_human_request_escalates():
    decision = escalation.check("Can I please talk to a human?")
    assert decision is not None
    assert decision["reason"] == "Customer asked for a human"
    assert decision["priority"] == "high"


def test_normal_order_question_does_not_escalate():
    assert escalation.check("Where is my order LMN-10428?") is None


def test_large_refund_escalates():
    decision = escalation.check("I want a refund of $450 for the boots")
    assert decision is not None
    assert decision["category"] == "refund"
    assert "approval" in decision["reason"].lower()


def test_small_refund_does_not_escalate():
    assert escalation.check("Can I get a refund of $40 for the socks?") is None


def test_legal_threat_is_urgent():
    decision = escalation.check("This is theft, I will sue you")
    assert decision is not None
    assert decision["priority"] == "urgent"
    assert decision["reason"] == "Legal or chargeback threat"


def test_security_concern_is_urgent():
    decision = escalation.check("Someone hacked my account and made unauthorized charges")
    assert decision is not None
    assert decision["priority"] == "urgent"


def test_abusive_language_escalates():
    decision = escalation.check("This is a scam, you idiots")
    assert decision is not None
    assert decision["reason"] == "Abusive language"


def test_frustration_signal_escalates():
    decision = escalation.check("This is ridiculous, it is the third time I am asking")
    assert decision is not None
    assert decision["reason"] == "Customer is clearly frustrated"


def test_out_of_scope_request_escalates():
    decision = escalation.check("Can you sponsor our hiking club this season?")
    assert decision is not None
    assert decision["reason"] == "Out-of-scope request"


def test_handoff_summary_contains_context():
    messages = [
        {"role": "assistant", "content": "Can you share the order ID?"},
        {"role": "user", "content": "LMN-10391, the boots arrived scuffed."},
    ]
    summary = escalation.build_summary(messages, "Refund above the approval limit", "Customer wants $189 back.")
    assert "Refund above the approval limit" in summary
    assert "LMN-10391" in summary
    assert "Customer:" in summary


def test_signed_cookie_roundtrip():
    signed = security.sign("42")
    assert security.unsign(signed) == "42"
    tampered = signed.replace("42.", "43.", 1)
    assert security.unsign(tampered) is None
    assert security.unsign("garbage") is None
