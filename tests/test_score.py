from erpilot.score import match


def test_numbers_written_as_text():
    assert match([(1.27,)], [["1.27"]])
    assert match([(1375000,)], [["1,375,000.00"]])
    assert match([(4482511.8,)], [["4482511.8 AED"]])
    assert match([(1, 5.0)], [["01", 5]])


def test_tolerance_and_wrong_answers():
    assert match([(14519898.99,)], [["14519899.99"]])  # one part in a million is accepted
    assert not match([(14519898.99,)], [["14519999.99"]])
    assert not match([(19,)], [])
    assert not match([("PROJ-011",)], [["PROJ-012"]])
    assert not match([(1,), (2,)], [(2,), (1,)], ordered=True)
