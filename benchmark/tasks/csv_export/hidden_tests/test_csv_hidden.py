from csv_export import to_csv


def test_quoting():
    assert to_csv([{"name": "a,b", "q": 'say "hi"'}]).splitlines()[1] == '"a,b","say ' + '""hi""' + '"'


def test_empty():
    assert to_csv([]) == ""
