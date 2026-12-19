import pytest

from app.services.universities import Named, search

NAMES = [
    "Osiyo xalqaro universiteti",
    "Buxoro davlat universiteti",
    "Toshkent davlat texnika universiteti",
    "Toshkent davlat iqtisodiyot universiteti",
    "Mirzo Ulug‘bek nomidagi O‘zbekiston Milliy universiteti",
    "Samarqand davlat chet tillar instituti",
    "Qarshi davlat universiteti",
    "Muhammad al-Xorazmiy nomidagi Toshkent axborot texnologiyalari universiteti",
    "Sharof Rashidov nomidagi Samarqand davlat universiteti",
    "Farg‘ona davlat universiteti",
    "Alisher Navoiy nomidagi Toshkent davlat o‘zbek tili va adabiyoti universiteti",
    "Chirchiq davlat pedagogika universiteti",
]
UNIVERSITIES = [Named(i, name) for i, name in enumerate(NAMES, 1)]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Osiyo xalqaro universiteti", 1),
        ("осиё халқаро", 1),
        ("osiyo halqaro", 1),
        ("Osyo xalkaro universitet", 1),
        ("OXU", 1),
        ("buxoro", 2),
        ("Бухоро давлат университети", 2),
        ("buhoro davlat", 2),
        ("bux", 2),
        ("TDTU", 3),
        ("toshkent texnika", 3),
        ("iqtisodiyot", 4),
        ("ulugbek", 5),
        ("Мирзо Улуғбек", 5),
        ("o'zbekiston milliy", 5),
        ("ozbekiston milliy", 5),
        ("samarkand chet tillar", 6),
        ("карши", 7),
        ("TATU", 8),
        ("ТАТУ", 8),
        ("O'zMU", 5),
        ("ЎзМУ", 5),
        ("SamDU", 9),
        ("СамДУ", 9),
        ("BuxDU", 2),
        ("FarDU", 10),
        ("TDIU", 4),
        ("SamDChTI", 6),
        ("ToshDO'TAU", 11),
        ("ChDPU", 12),
        ("QarDU", 7),
        ("SamDU universiteti", 9),
    ],
)
def test_search_finds_the_university_first(query, expected):
    found = search(query, UNIVERSITIES)
    assert found and found[0].id == expected


@pytest.mark.parametrize(
    "query", ["", "a", "!!!", "Garvard", "qwerty asdf", "Nukus davlat", "AQShU", "tat"]
)
def test_search_finds_nothing_for_other_names(query):
    assert search(query, UNIVERSITIES) == []
