"""beatsync-openfilm: BGM 节拍/能量同步的延时摄影剪辑引擎。

The package is intentionally small and frame-exact at the OpenFilm boundary:
audio analysis -> energy sections -> shot plan -> timeline.json -> OpenFilm
contracts (openfilm_timeline.json + overlays.json).
"""

__version__ = "1.0.0"

__all__ = ["__version__"]
