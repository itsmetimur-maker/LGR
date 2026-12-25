"""Guarded lifecycle for direct-API provider synchronization sessions."""
from __future__ import annotations


from .. import cloud_sync
from .credentials import CredentialVault
from .factory import create_storage_provider
from .profile import load_profile


def assert_provider_linkage_is_safe(cfg, provider_id: str) -> None:
    """Refuse to silently fork a device still linked to the legacy folder protocol."""
    provider_checkpoint = cloud_sync.provider_snapshot_baseline_path(cfg, provider_id)
    legacy_checkpoint = cloud_sync.snapshot_baseline_path(cfg)
    legacy_journal = cloud_sync.baseline_path(cfg)
    legacy_folder_config = cloud_sync.folder_config(cfg)
    legacy_linked = (
        legacy_checkpoint.is_file()
        or legacy_journal.is_file()
        or legacy_folder_config.is_file()
    )
    other_provider_checkpoints = [
        path for path in cfg.data_dir.glob("snapshot-sync-state-*.json")
        if path != provider_checkpoint
    ]
    if other_provider_checkpoints and not provider_checkpoint.is_file():
        other_names = ", ".join(sorted(path.stem.removeprefix("snapshot-sync-state-")
                                      for path in other_provider_checkpoints))
        raise cloud_sync.SyncError(
            "На этом компьютере уже подключена другая история прямой синхронизации "
            f"({other_names}). Нельзя создавать вторую главную базу. "
            "Сначала выполните проверенный перенос снимка на новый провайдер."
        )
    if legacy_linked and not provider_checkpoint.is_file():
        raise cloud_sync.SyncError(
            "На этом компьютере сохранена привязка старой синхронизации через локальную "
            "папку Dropbox или старый журнал. Сначала согласуйте прежнюю облачную историю "
            "и локальную базу. "
            "Автоматическое создание отдельной истории для нового провайдера запрещено."
        )


def prepare_provider_session(cfg, *, input_func=input):
    """Perform a guarded pre-start exchange and return (exchange_callback, provider)."""
    from .. import cloud_sync as sync

    profile = load_profile(cfg.data_dir)
    assert_provider_linkage_is_safe(cfg, profile.provider_id)

    vault = CredentialVault(cfg.data_dir)
    credentials = vault.load(profile.provider_id)
    if credentials is None:
        raise sync.SyncError(
            "Аккаунт провайдера не подключён. Выполните: "
            "python backend/provider_sync.py connect"
        )
    snapshot_password = credentials.get("snapshot_password")
    if not isinstance(snapshot_password, str) or len(snapshot_password) < 12:
        raise sync.SyncError(
            "Не сохранён пароль шифрования общей базы. Повторите подключение провайдера."
        )

    if not cfg.db_path.is_file():
        raise sync.SyncError("Локальная база LifeGraph не найдена. Запуск отменён.")

    provider, _token_manager = create_storage_provider(profile, vault)
    try:
        provider_checkpoint = sync.provider_snapshot_baseline_path(
            cfg, profile.provider_id
        )
        remote = provider.stat(profile.object_key)
        linked = provider_checkpoint.is_file()

        if linked and remote is None:
            raise sync.SyncError(
                "Локальная контрольная точка провайдера существует, но облачный объект "
                "не найден. Возможно, он удалён или путь настроен неверно. "
                "Автоматическая инициализация запрещена."
            )

        initialize = False
        if remote is None and not linked:
            print("\nВ выбранном облачном хранилище ещё нет снимка LifeGraph.")
            print("Будет создана новая зашифрованная история из локальной базы:")
            print(" ", cfg.db_path)
            answer = input_func("Для создания новой истории введите ДА: ").strip().casefold()
            if answer != "да":
                raise sync.SyncError("Создание общей истории отменено.")
            initialize = True
        elif remote is not None and not linked:
            print("\nВ выбранном облачном хранилище обнаружена существующая история LifeGraph.")
            print("Этот компьютер будет присоединён к ней с проверкой и первичным слиянием.")
            answer = input_func("Для подключения к существующей истории введите ДА: ").strip().casefold()
            if answer != "да":
                raise sync.SyncError("Подключение к существующей истории отменено.")

        device = profile.device_name
        print("\nПровайдер:", profile.provider_id)
        print("Облачный объект:", profile.object_key)
        print("Серверная ревизия:", remote.revision if remote else "(создание)")
        print("Перед запуском:", sync.synchronize_with_provider(
            cfg,
            provider,
            snapshot_password,
            device,
            initialize=initialize,
            object_key=profile.object_key,
        ))

        def exchange():
            return sync.synchronize_with_provider(
                cfg,
                provider,
                snapshot_password,
                device,
                object_key=profile.object_key,
            )

        return exchange, provider
    except Exception:
        provider.close()
        raise
