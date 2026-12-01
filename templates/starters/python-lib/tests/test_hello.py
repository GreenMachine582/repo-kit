from ${package} import hello


def test_hello_default() -> None:
    assert hello() == "hello, world"


def test_hello_named() -> None:
    assert hello("there") == "hello, there"
