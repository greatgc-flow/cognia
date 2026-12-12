from collections.abc import Iterable

from cognia.contracts.lab import Compatibility, Engine, EngineId, PlannedFile


class EngineRegistry:
    def __init__(self, engines: Iterable[Engine] = ()) -> None:
        self._engines: dict[EngineId, Engine] = {}
        for engine in engines:
            if engine.engine_id == "none" or engine.engine_id in self._engines:
                raise ValueError("Engine IDs must be unique and concrete.")
            self._engines[engine.engine_id] = engine

    def __getitem__(self, engine_id: EngineId) -> Engine:
        return self._engines[engine_id]

    def compatibility_for(self, files: list[PlannedFile], card: dict) -> Compatibility:
        reasons = []
        for engine in self._engines.values():
            result = engine.compatibility(files, card)
            if result.status == "SUPPORTED":
                return result
            reasons.extend(f"{engine.engine_id}: {reason}" for reason in result.reasons or (result.status,))
        return Compatibility(status="UNSUPPORTED", reasons=tuple(reasons or ["No inference engines are registered."]))
