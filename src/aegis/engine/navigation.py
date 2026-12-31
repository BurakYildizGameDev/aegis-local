"""Hedef ekrana giden yol, daha önce görülmemiş ekrandan da.

Ekran kimliği görünen öğelere bağlıdır: liste henüz çizilmemişken okunan ana ekran, bilinenden farklı bir
kimlik alır ve grafikte hiçbir kenarı yoktur. Böyle bir ekranda aynı pencerenin bilinen hâllerine bakılır:
onlardan hedefe giden yolun ilk adımındaki öğe şu an da görünüyorsa (ya da ilk adım BACK ise) yol buradan da
geçerlidir.

Bu ekrandan bilinen yol varsa da daha kısası aranır. Ölçüldü: "Kaydet"ten sonra listesi değişen ana ekranda
düzenleyicinin düğmesi görünürken dolambaçlı yol (başka ekran → geri → düğme) seçiliyor, geri dönüş yine aynı
hâle getirdiği için düzenleyiciye hiç varılmıyordu.

Bilinen hâlden ödünç alınan ilk adım bu ekranda uygulamadan çıkardıysa kullanılmaz: arama açıkken BACK aramayı
kapatır, aynı pencerenin aramasız hâlinde uygulamayı kapatır. Çökmeyle gelen çıkış sayılmaz: çökme önceki
aksiyonun gecikmiş sonucu olabilir. Ölçüldü (52847071530, tohum 3): "Kaydet"in 1,5 sn sonraki çökmesi
"Ayarlar"a basılırken geldi; koşunun kalanında Ayarlar'ın arkasındaki forma gidilemedi.
"""

from __future__ import annotations

from aegis.core.models import Action, ActionType, Locator, ScreenState
from aegis.engine.screen_graph import action_signature
from aegis.engine.strategies.base import ScreenGraphView


def find_path(graph: ScreenGraphView, screen: ScreenState, goal: str) -> list[Action] | None:
    best = graph.path_to(goal, screen.screen_hash)
    for sibling in graph.siblings(screen.screen_hash):
        if best is not None and len(best) <= 1:
            break
        path = graph.path_to(goal, sibling)
        if not path or (best is not None and len(path) >= len(best)):
            continue
        if _leaves_by_itself(graph, screen.screen_hash, action_signature(path[0])):
            continue
        if path[0].type is ActionType.BACK or is_visible(screen, path[0].target):
            best = path
    return best


def _leaves_by_itself(graph: ScreenGraphView, screen_hash: str, signature: str) -> bool:
    exits = sum(n for t, n in graph.targets(screen_hash, signature).items() if not graph.is_target(t))
    return exits > graph.faulty_count(screen_hash, signature)


def is_visible(screen: ScreenState, target: Locator | None) -> bool:
    if target is None:
        return False
    for element in screen.elements:
        locator = element.locator
        if not element.enabled:
            continue
        if target.resource_id or locator.resource_id:
            if target.resource_id == locator.resource_id:
                return True
        elif (target.content_desc, target.text) != (None, None) and (
            target.class_name,
            target.content_desc,
            target.text,
        ) == (locator.class_name, locator.content_desc, locator.text):
            return True
    return False
