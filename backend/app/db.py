from sqlalchemy import URL, create_engine


def connect(url: URL):
    return create_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 3, "gssencmode": "disable"},
    )
