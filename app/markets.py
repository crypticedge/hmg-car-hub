"""The markets the underlying library knows. Only the United States has been used with a real car."""

ALL = ('hyundai', 'kia', 'genesis')


def market(name, region, brands, temp):
    low, high, default = temp
    return {'name': name, 'region': region, 'brands': brands,
            'unit': 'F' if low > 50 else 'C', 'min': low, 'max': high, 'default': default,
            'step': 1 if low > 50 else 0.5}


# region numbers and temperature ranges are those of hyundai_kia_connect_api
MARKETS = {
    'usa': market('United States', 3, ALL, (62, 82, 72)),
    'canada': market('Canada', 2, ALL, (16, 31.5, 21)),
    'europe': market('Europe', 1, ALL, (14, 31.5, 21)),
    'europe_new': market('Europe (newer app platform)', 9, ALL, (14, 31.5, 21)),
    'australia': market('Australia', 5, ALL, (17, 26.5, 21)),
    'nz': market('New Zealand', 7, ('kia',), (17, 26.5, 21)),
    'india': market('India', 6, ('hyundai', 'kia'), (14, 29.5, 21)),
    'china': market('China', 4, ('hyundai', 'kia'), (14, 29.5, 21)),
    'brazil': market('Brazil', 8, ('hyundai',), (16, 30, 21)),
}
MARKETS['brazil']['step'] = 1  # that server takes whole degrees


def get(config):
    return MARKETS[config.get('market') or 'usa']


def us_bluelink(config):
    """Hyundai and Genesis in the USA: the one service with trips, equipment and surround photos here."""
    return (config.get('market') or 'usa') == 'usa' and config.get('brand') != 'kia'


def temperature(config, value=None):
    """A requested temperature, inside what the market accepts."""
    m = get(config)
    value = m['default'] if value in (None, '') else float(value)
    value = max(m['min'], min(value, m['max']))
    return int(round(value)) if m['step'] == 1 else round(value * 2) / 2
