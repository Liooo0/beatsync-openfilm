"""Typed errors used by both the library and the CLI."""


class BeatsyncError(Exception):
    """Base class for expected, user-actionable failures."""


class AudioAnalysisError(BeatsyncError):
    """The BGM cannot be decoded or does not contain a usable beat."""


class TimelineError(BeatsyncError):
    """A valid shot plan cannot be produced from the inputs."""


class ContractError(BeatsyncError):
    """An OpenFilm/overlay contract would be violated."""


class SynthesisError(BeatsyncError):
    """Test media could not be synthesized (ffmpeg missing/failed)."""
