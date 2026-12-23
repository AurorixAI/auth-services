"""UZ-С6 (the sweep of the Uzbek screens on the real server): the sum of a receipt in Uzbek words; a sentence of the server in a field of the kind «data» is named by the journal."""
import json
import random

import pytest

from src.auth import money_words
from src.core.uz import outgoing, runtime
from src.core.uz.phrases_money import _amount_words, number_words

HAND = {      # written by hand, not by the code
    0: "Nol soʻm", 1: "Bir soʻm", 10: "Oʻn soʻm", 19: "Oʻn toʻqqiz soʻm", 100: "Yuz soʻm", 1_000: "Bir ming soʻm", 100_000: "Yuz ming soʻm", 185_000: "Yuz sakson besh ming soʻm",
    800_000: "Sakkiz yuz ming soʻm", 1_000_000: "Bir million soʻm", 1_250_500: "Bir million ikki yuz ellik ming besh yuz soʻm", 12_034_006: "Oʻn ikki million oʻttiz toʻrt ming olti soʻm",
    2_000_000_000: "Ikki milliard soʻm", 999_999_999_999: "Toʻqqiz yuz toʻqson toʻqqiz milliard toʻqqiz yuz toʻqson toʻqqiz million toʻqqiz yuz toʻqson toʻqqiz ming toʻqqiz yuz toʻqson toʻqqiz soʻm",
}
VALUE = {"nol": 0, "bir": 1, "ikki": 2, "uch": 3, "toʻrt": 4, "besh": 5, "olti": 6, "yetti": 7, "sakkiz": 8, "toʻqqiz": 9, "oʻn": 10, "yigirma": 20, "oʻttiz": 30, "qirq": 40, "ellik": 50,
         "oltmish": 60, "yetmish": 70, "sakson": 80, "toʻqson": 90}
SCALE = {"ming": 1_000, "million": 1_000_000, "milliard": 1_000_000_000}


def read(words: str) -> int:
    """The number a person reads in the words (its own way: it shares nothing with the code that writes them)."""
    total = part = 0
    for word in words.split():
        if word in SCALE:
            total, part = total + part * SCALE[word], 0
        elif word == "yuz":
            part = (part % 10 or 1) * 100 + part // 10 * 1000          # a hundred stands after its digit
        else:
            part += VALUE[word]
    return total + part


@pytest.mark.parametrize("amount, words", HAND.items())
def test_the_sum_in_words_by_hand(amount, words):
    assert _amount_words(amount) == words


def test_the_words_read_back_as_the_same_number():
    rnd = random.Random(6)
    amounts = [*range(0, 1_200), *(rnd.randrange(10 ** rnd.randint(1, 12)) for _ in range(5_000)), money_words.MAX_AMOUNT]
    assert [a for a in amounts if read(number_words(a)) != a] == []


def test_a_phrase_of_the_server_in_a_field_of_the_data_is_named_by_the_journal(monkeypatch):
    outgoing.load_fields()
    noted = []
    monkeypatch.setattr(runtime, "note", lambda site, why, text=None, field="": noted.append((site, why, field)))
    reg = {"Пауза 01.01–05.01": "Pauza 01.01–05.01", "Долг": runtime.NO}
    body = json.dumps({"details": ["Пауза 01.01–05.01", "Долг", "Анна Ли"], "name": "Анна"}, ensure_ascii=False).encode()
    assert outgoing.translate_json(body, reg, "GET /some") is None                      # nothing is guessed: the answer is untouched
    assert noted == [("GET /some", "data_field", "details")]                              # the phrase this request translated; a person's words and a phrase without a translation say nothing here
