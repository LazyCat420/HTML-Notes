"""Shared spoken-preview sentence selection regression tests."""
from app.canvas_manager import _spoken_summary
from app.presentation.speech import (
    first_sentences,
    split_sentences,
    trim_spoken_summary,
)


def test_single_letter_initials_do_not_clip_names():
    assert first_sentences("J. R. Smith won. Fans celebrated.") == (
        "J. R. Smith won. Fans celebrated.")
    assert split_sentences(
        "John F. Kennedy Airport reopened. Travelers cheered."
    ) == ["John F. Kennedy Airport reopened.", "Travelers cheered."]


def test_numeric_sentence_endings_still_split():
    text = "Stocks gained 5. Apple led trading. More tomorrow."
    assert split_sentences(text) == [
        "Stocks gained 5.", "Apple led trading.", "More tomorrow."]
    assert first_sentences(text) == "Stocks gained 5. Apple led trading."


def test_numbered_instructions_keep_their_markers():
    assert split_sentences("1. Boil water. 2. Add pasta.") == [
        "1. Boil water.", "2. Add pasta."]
    assert split_sentences("Method:\n1. Mix flour.\n2. Bake dough.") == [
        "Method: 1. Mix flour.", "2. Bake dough."]
    assert split_sentences(
        "Instructions\n**1. Mix flour.**\n**2. Bake dough.**"
    ) == ["Instructions 1. Mix flour.", "2. Bake dough."]


def test_abbreviations_still_stay_attached():
    assert split_sentences(
        "The U.S. economy grew. Next sentence here. Third one."
    ) == [
        "The U.S. economy grew.", "Next sentence here.", "Third one."]


def test_spoken_summary_clip_protects_line_start_numbered_steps():
    assert _spoken_summary(
        "data_card", {"answer": "## Steps\n1. Mix flour.\n2. Bake."}
    ) == "Steps 1. Mix flour."
    assert _spoken_summary(
        "data_card", {"answer": "The U.S. economy grew. Next sentence."}
    ) == "The U.S. economy grew."


def test_trim_spoken_summary_enforces_sentence_and_word_limits():
    text = (
        "Dr. Smith visited the U.S. capital today. "
        "He met with St. Jude staff. Third sentence omitted."
    )
    assert trim_spoken_summary(text) == (
        "Dr. Smith visited the U.S. capital today. "
        "He met with St. Jude staff."
    )
    assert trim_spoken_summary(text, max_sentences=1) == (
        "Dr. Smith visited the U.S. capital today.")

    long_one = " ".join(f"word{i}" for i in range(40))
    clamped = trim_spoken_summary(long_one)
    assert len(clamped.rstrip("…").split()) == 25
    assert clamped.endswith("…")
    assert trim_spoken_summary(text, max_sentences=0) == ""
    assert trim_spoken_summary(text, max_words=0) == ""
