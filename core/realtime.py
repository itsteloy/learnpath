import hashlib
import time

from django.apps import apps
from django.core.cache import cache
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

REALTIME_VERSION_KEY = "core:realtime:version"
REALTIME_DB_SIGNATURE_KEY = "core:realtime:db-signature"


def bump_realtime_version():
    cache.set(REALTIME_VERSION_KEY, str(time.time_ns()), None)


def get_realtime_version():
    version = cache.get(REALTIME_VERSION_KEY)
    if not version:
        bump_realtime_version()
        version = cache.get(REALTIME_VERSION_KEY)
    return f"{version}:{get_database_signature()}"


def get_database_signature():
    cached = cache.get(REALTIME_DB_SIGNATURE_KEY)
    if cached:
        return cached

    digest = hashlib.sha256()
    for model in apps.get_app_config("core").get_models():
        fields = [field.attname for field in model._meta.concrete_fields]
        if not fields:
            continue
        digest.update(model._meta.label_lower.encode())
        try:
            for row in model.objects.order_by(model._meta.pk.attname).values_list(*fields):
                digest.update(repr(row).encode("utf-8", errors="ignore"))
        except Exception:
            continue

    signature = digest.hexdigest()
    cache.set(REALTIME_DB_SIGNATURE_KEY, signature, 2)
    return signature


def _is_core_model(sender):
    return getattr(sender._meta, "app_label", "") == "core"


@receiver(post_save)
def realtime_model_saved(sender, **kwargs):
    if _is_core_model(sender):
        bump_realtime_version()


@receiver(post_delete)
def realtime_model_deleted(sender, **kwargs):
    if _is_core_model(sender):
        bump_realtime_version()


def _connect_m2m_signals():
    for model in apps.get_app_config("core").get_models():
        for field in model._meta.many_to_many:
            m2m_changed.connect(
                realtime_m2m_changed,
                sender=field.remote_field.through,
                weak=False,
                dispatch_uid=f"core_realtime_m2m_{model._meta.label_lower}_{field.name}",
            )


def realtime_m2m_changed(sender, **kwargs):
    action = kwargs.get("action", "")
    if action.startswith(("post_", "pre_clear")):
        bump_realtime_version()


_connect_m2m_signals()
