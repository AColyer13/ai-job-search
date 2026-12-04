

def test_a_provider_that_answers_with_its_own_working_notes_is_not_used():
    import apply_answers as aa
    from types import SimpleNamespace
    note = "I have created [implementation_plan.md](file:///C:/x/brain/implementation_plan.md) for your review."
    run = lambda *a, **k: SimpleNamespace(ok=True, text=note, provider="antigravity", attempts=[])  # noqa: E731
    text, why = aa.draft("Why us?", {"title": "t", "company": "c"}, run)
    assert text is None and "working notes" in why
