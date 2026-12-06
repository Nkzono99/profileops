from profileops.core import normalize as n


def test_doi():
    assert n.doi("https://doi.org/10.1234/ABC.def") == "10.1234/abc.def"
    assert n.doi("doi: 10.1029/2020JA028000.") == "10.1029/2020ja028000"
    assert n.doi(["", "10.5555/x"]) == "10.5555/x"
    assert n.doi("not a doi") is None


def test_arxiv():
    assert n.arxiv("arXiv:2301.00001v2") == "2301.00001"
    assert n.arxiv("https://arxiv.org/abs/2301.00001") == "2301.00001"
    assert n.arxiv("10.48550/arXiv.2301.00001") == "2301.00001"
    assert n.arxiv("astro-ph/0601001") == "astro-ph/0601001"
    assert n.arxiv("garbage") is None


def test_date():
    assert n.date("2023-5-1") == "2023-05-01"
    assert n.date("2023年5月") == "2023-05"
    assert n.date("2023") == "2023"
    assert n.date([2021, 11]) == "2021-11"
    assert n.date("2023-13-01") == "2023"
    assert n.date("") is None


def test_ids_and_keys():
    assert n.orcid("https://orcid.org/0000-0002-1825-0097") == "0000-0002-1825-0097"
    assert n.grant_number("22K 12345") == "22K12345"
    assert n.isbn("978-4-00-000000-2") == "9784000000002"
    assert n.title_key("Surface <i>charging</i> of Lunar craters!") == n.title_key("surface charging of lunar craters")
    assert n.title_key("月面　ダスト") == n.title_key("月面ダスト")
    assert n.pages("100", "112") == "100-112"
    assert n.slug("The Surface Charging of Lunar Craters in Wind") == "surface-charging-lunar-craters"
