"""Ad → sınıf kaydı (sürücüler, oracle'lar, stratejiler).

Adlar yapılandırmadan geldiği için bilinmeyen ad `ConfigError` ile, geçerli adların listesiyle
bildirilir. İleride entry point tabanlı eklentiler aynı arayüzü kullanabilir.
"""

from __future__ import annotations

from collections.abc import Callable

from aegis.core.errors import ConfigError


class Registry[T]:
    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._items: dict[str, T] = {}

    def register(self, name: str) -> Callable[[T], T]:
        """Dekoratör: `@strategies.register("random_walk")`."""

        def decorator(item: T) -> T:
            self.add(name, item)
            return item

        return decorator

    def add(self, name: str, item: T) -> None:
        if not name or name != name.strip():
            raise ValueError(f"geçersiz {self.kind} adı: {name!r}")
        if name in self._items:
            raise ValueError(f"{self.kind} zaten kayıtlı: {name!r}")
        self._items[name] = item

    def get(self, name: str) -> T:
        try:
            return self._items[name]
        except KeyError:
            available = ", ".join(self.names()) or "(yok)"
            raise ConfigError(f"bilinmeyen {self.kind}: {name!r}; geçerli değerler: {available}") from None

    def names(self) -> list[str]:
        return sorted(self._items)

    def __contains__(self, name: object) -> bool:
        return name in self._items

    def __len__(self) -> int:
        return len(self._items)
