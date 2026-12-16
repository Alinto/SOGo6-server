"""
Update script used by the tests, it only records its calls
"""
CALLS: list[str] = []


def update() -> None:
    CALLS.append("update")
