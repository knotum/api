from knotum_core.logging import LoggingSettings as CoreLoggingSettings


class LoggingSettings(CoreLoggingSettings):
    """knotum API logging settings."""

    app_name: str = "knotum-api"
