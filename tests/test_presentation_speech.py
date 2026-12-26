"""Shared spoken-preview sentence selection regression tests."""
from app.presentation.speech import first_sentences, split_sentences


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
