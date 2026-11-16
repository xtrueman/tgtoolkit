"""Модуль для работы с конфигурацией через OmegaConf"""

import os
from pathlib import Path

import omegaconf

config_dir = Path(__file__).parent.parent / "config"


class AttrDict(dict):
    """Dict с поддержкой attribute access (cfg.section.key)."""
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)


def _to_native(obj):
    """Рекурсивно конвертирует OmegaConf-ноды в нативные Python-типы."""
    if isinstance(obj, (omegaconf.DictConfig, dict)):
        return AttrDict({k: _to_native(v) for k, v in obj.items()})
    if isinstance(obj, (omegaconf.ListConfig, list)):
        return [_to_native(item) for item in obj]
    return obj


def get_configs_list() -> list[Path]:
    yaml_files = sorted(config_dir.glob("*.yaml"))
    config_files = [f for f in yaml_files if f.name != "local.yaml"]
    local_config_path = config_dir / "local.yaml"
    if local_config_path.exists():
        config_files.append(local_config_path)
    return config_files


def load_config(config_name: str) -> AttrDict:
    config_name = config_name.endswith(".yaml") and config_name or f"{config_name}.yaml"
    config_path = config_dir / config_name
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")
    cfg = omegaconf.OmegaConf.load(config_path)
    if isinstance(cfg, omegaconf.ListConfig):
        raise TypeError(f"Config must be a mapping (DictConfig), got ListConfig: {config_path}")
    return _to_native(cfg)


def load_std_configs() -> AttrDict:
    config_files = get_configs_list()
    if not config_files:
        raise FileNotFoundError(f"No YAML config files found in {config_dir}")
    configs: list[omegaconf.DictConfig] = []
    for config_path in config_files:
        cfg_obj = omegaconf.OmegaConf.load(config_path)
        if isinstance(cfg_obj, omegaconf.ListConfig):
            raise TypeError(f"Config must be a mapping (DictConfig), got ListConfig: {config_path}")
        configs.append(cfg_obj)  # type: ignore[arg-type]
    merged = omegaconf.OmegaConf.merge(*configs)
    if isinstance(merged, omegaconf.ListConfig):
        raise TypeError("Merged config must be a DictConfig, got ListConfig")
    result = _to_native(merged)
    if config_files[-1].name == 'local.yaml':
        local_accounts = configs[-1].get('tgaccs')
        if isinstance(local_accounts, omegaconf.DictConfig) and isinstance(result.get('tgaccs'), dict):
            accounts = result['tgaccs']
            result['tgaccs'] = AttrDict((name, accounts[name]) for name in dict.fromkeys((*local_accounts, *accounts)))
    return result


def telegram_accounts(settings=None):
    settings = cfg if settings is None else settings
    accounts = settings.get('tgaccs', {})
    if not isinstance(accounts, dict):
        raise ValueError('Секция tgaccs должна быть словарём аккаунтов')
    for name, value in accounts.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError('Имена аккаунтов в tgaccs должны быть непустыми строками')
        if not isinstance(value, dict):
            raise ValueError(f'Реквизиты аккаунта {name} в tgaccs должны быть словарём')
    return accounts


def telegram_account(name=None):
    accounts = telegram_accounts()
    if not accounts:
        raise ValueError('Не настроены Telegram-аккаунты в config/local.yaml')
    if name is None:
        return next(iter(accounts.values()))
    if name not in accounts:
        raise ValueError(f'Неизвестный Telegram-аккаунт: {name}. Доступны: {", ".join(accounts)}')
    return accounts[name]


cfg: AttrDict = load_std_configs()

if os.environ.get("TGTOOLKIT_DEBUG") == "1":
    cfg.logging.loglevel = "debug"
