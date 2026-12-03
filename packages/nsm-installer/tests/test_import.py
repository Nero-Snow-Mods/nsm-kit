import nsm_installer


def test_has_version():
    assert isinstance(nsm_installer.__version__, str) and nsm_installer.__version__
