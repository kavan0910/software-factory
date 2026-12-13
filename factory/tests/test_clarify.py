def test_tpm_questions_that_repeat_pm_are_dropped():
    from types import SimpleNamespace as Q

    from swfactory.clarify import new_questions

    pm = [
        Q(text="Which task fields should be included in the CSV export?"),
        Q(text="Should archived tasks be included?"),
    ]
    tpm = [
        Q(text="Which specific task fields should be included in the CSV export?"),  # seen on a real Gemini run
        Q(text="Should completed or archived tasks be included by default?"),
        Q(text="How large can a project's task list get before streaming matters?"),
    ]
    assert [q.text for q in new_questions(pm, tpm)] == [tpm[2].text]
