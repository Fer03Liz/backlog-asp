from backlog_asp.domain.cuentas import cuentas


def test_agrupa_por_dominio_y_marca():
    de = cuentas({"1": "ISHOP ANDINO", "2": "ISHOP CHIPICHAPE", "3": "MAC CENTER UNICENTRO", "4": "MAC CENTER TESORO"},
                 {"1": "ishop.com.co", "3": "maccenter.com.co"})
    assert de == {"1": "ISHOP", "2": "ISHOP", "3": "MAC CENTER", "4": "MAC CENTER"}


def test_no_mezcla_cuentas():
    # Correos personales no unen tiendas; una marca con dos dominios no adopta a la tienda sin correo
    de = cuentas({"1": "ALFA NORTE", "2": "BETA SUR", "3": "ISHOP A", "4": "ISHOP B", "5": "ISHOP C"},
                 {"1": "gmail.com", "2": "gmail.com", "3": "a.com", "4": "b.com"})
    assert de["1"] == "ALFA" and de["2"] == "BETA"
    assert len({de["3"], de["4"], de["5"]}) == 3


def test_varios_destinatarios_llegan_todos():
    from backlog_asp.application.correos import mensaje
    msg = mensaje({"email": "a@x.com; b@x.com", "cc": "c@x.com; d@x.com", "subject": "s", "body": "b"}, "yo@x.com")
    assert [a.addr_spec for a in msg["To"].addresses] == ["a@x.com", "b@x.com"]
    assert [a.addr_spec for a in msg["Cc"].addresses] == ["c@x.com", "d@x.com"]
