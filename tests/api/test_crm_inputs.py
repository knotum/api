"""``normalize_contact_value``: the one function every contact value passes, in the API and in the services (CRM-16)."""

import unicodedata

import pytest

from app.core.db.models import ContactInfoType
from app.services.crm.inputs import MAX_CONTACT_VALUE_LENGTH, normalize_contact_value

EMAIL, PHONE = ContactInfoType.EMAIL, ContactInfoType.PHONE

# Letters whose lowercase form is longer, or is no longer NFC once lowercased: "J" + caron lowercases
# to "j" + caron, which NFC then composes to U+01F0.
TRICKY_LOCAL_PARTS = ["J̌x", "Ϊ̀x", "İx", "STRASSE", "ẞ", "ǅ", "Å"]


# One mobile number the way people write it down; a national form is read with the default region.
SPELLINGS_OF_ONE_NUMBER = [
    "0171 1234567",
    "+49 171 1234567",
    "0049 171 1234567",
    "+49 (0)171 1234567",
    "0171/1234567",
    "0171-123 45 67",
    "+491711234567",
]


@pytest.mark.parametrize(
    ("type", "raw", "normalized"),
    [
        (EMAIL, "  Max.Mustermann@Example.COM ", "max.mustermann@example.com"),
        (EMAIL, "Max Mustermann <Max@Example.com>", "max@example.com"),
        (PHONE, " +49 151\t234 567\n", "+49151234567"),
        (PHONE, "0151/234-567", "+49151234567"),
        *[(PHONE, raw, "+491711234567") for raw in SPELLINGS_OF_ONE_NUMBER],
        (PHONE, "030 1234567", "+49301234567"),
        (PHONE, "+1 650 253 0000", "+16502530000"),
    ],
)
def test_a_contact_value_is_stored_in_one_normal_form_that_a_second_pass_keeps(
    type: ContactInfoType, raw: str, normalized: str
):
    """Every spelling of one phone number is the same E.164 form; a national one is read as German, a foreign one
    keeps its country."""
    assert normalize_contact_value(type, raw) == normalized
    assert normalize_contact_value(type, normalized) == normalized


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("0800 FLOWERS", "Value is not a valid phone number"),
        ("+49171123456a", "Value is not a valid phone number"),
        ("0171 1234567 (Mama)", "Value is not a valid phone number"),
        ("+", "Value is not a valid phone number"),
        ("12", "Value is not a valid phone number"),
        ("112", "Value is not a valid phone number"),
        ("+49 171 12345678901234", "Value is not a valid phone number"),
        ("0171 1234567 und 0172 7654321", "Value is not a valid phone number"),
        # E.164 has no extension, and formatting would lose it without a word.
        *[
            (value, "Value is not a valid phone number: an extension is not supported, put it into the label")
            for value in ["0171 1234567 ext. 12", "0171 1234567x5", "0171 1234567 #5", "+49 171 1234567;ext=5"]
        ],
    ],
)
def test_what_has_no_e164_form_is_not_a_phone_number_and_an_extension_is_rejected_rather_than_dropped(
    value: str, message: str
):
    with pytest.raises(ValueError) as raised:
        normalize_contact_value(PHONE, value)

    assert str(raised.value) == message


@pytest.mark.parametrize("local", TRICKY_LOCAL_PARTS)
def test_normalizing_an_email_twice_changes_nothing(local: str):
    """The create routes normalize in the request model and again in the service."""
    once = normalize_contact_value(EMAIL, f"{local}@example.com")

    assert normalize_contact_value(EMAIL, once) == once
    assert once == once.lower()
    assert unicodedata.is_normalized("NFC", once)


def test_normalizing_is_a_fixed_point_across_letters_and_combining_marks():
    marks = ["", "̀", "́", "̌", "̈"]
    letters = [chr(code) for code in (*range(0x41, 0x250), *range(0x370, 0x530), *range(0x1E00, 0x2000))]
    checked = 0
    for letter in letters:
        for mark in marks:
            try:
                once = normalize_contact_value(EMAIL, f"{letter}{mark}x@example.com")
            except ValueError:
                continue
            checked += 1
            assert normalize_contact_value(EMAIL, once) == once, (hex(ord(letter)), mark.encode("unicode_escape"))

    assert checked > 1000


def test_two_spellings_that_normalize_alike_are_equal_after_one_pass():
    assert normalize_contact_value(EMAIL, "J̌x@example.com") == normalize_contact_value(EMAIL, "ǰx@example.com")


def test_an_address_that_only_fits_before_lowercasing_is_rejected_on_the_first_pass():
    """U+0130 lowercases to two code points: the stored form would exceed what an address may be."""
    with pytest.raises(ValueError):
        normalize_contact_value(EMAIL, "İ" * 100 + "@example.com")


@pytest.mark.parametrize(
    ("type", "value"),
    [
        (EMAIL, "not-an-email"),
        (EMAIL, ""),
        (PHONE, " \t "),
        (PHONE, "1" * (MAX_CONTACT_VALUE_LENGTH + 1)),
        (PHONE, "0171 9876543 (Mama)"),
        (PHONE, "0171 9876543 ext. 12"),
        (PHONE, "1\x00"),
        (PHONE, "1\ud83d"),
    ],
    ids=[
        "invalid e-mail",
        "empty e-mail",
        "blank phone",
        "oversized phone",
        "phone with a note",
        "phone with an extension",
        "nul",
        "lone surrogate",
    ],
)
def test_an_invalid_value_is_a_value_error_that_never_repeats_the_value(type: ContactInfoType, value: str):
    with pytest.raises(ValueError) as raised:
        normalize_contact_value(type, value)

    assert value.strip() == "" or value.strip() not in str(raised.value)
    assert raised.value.__cause__ is None
