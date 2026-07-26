from __future__ import annotations

import json
import threading
from pathlib import Path

from src.paths import data_dir, resource_root, safe_save_json

DATA_DIR = data_dir()
# Prefer writable user data; seed may also live in bundled resources
CORE_PATH = DATA_DIR / "en_ru_core.json"
USER_PATH = DATA_DIR / "user_dict.json"
_BUNDLED_CORE = resource_root() / "data" / "en_ru_core.json"


# Compact built-in seed for game UI / common English (used if file missing)
_SEED_EN_RU: dict[str, str] = {
    "open": "открыть",
    "close": "закрыть",
    "door": "дверь",
    "latch": "защёлка",
    "lever": "рычаг",
    "press": "нажать",
    "push": "толкнуть",
    "pull": "тянуть",
    "inspect": "осмотреть",
    "examine": "изучить",
    "take": "взять",
    "use": "использовать",
    "item": "предмет",
    "inventory": "инвентарь",
    "map": "карта",
    "key": "ключ",
    "lock": "замок",
    "locked": "заперто",
    "unlocked": "открыто",
    "save": "сохранить",
    "load": "загрузить",
    "settings": "настройки",
    "options": "параметры",
    "continue": "продолжить",
    "quit": "выйти",
    "exit": "выход",
    "start": "старт",
    "pause": "пауза",
    "resume": "продолжить",
    "health": "здоровье",
    "ammo": "патроны",
    "weapon": "оружие",
    "enemy": "враг",
    "attack": "атака",
    "defend": "защищать",
    "run": "бежать",
    "walk": "идти",
    "jump": "прыжок",
    "crouch": "присесть",
    "reload": "перезарядка",
    "shoot": "стрелять",
    "aim": "прицел",
    "craft": "крафт",
    "combine": "объединить",
    "search": "искать",
    "find": "найти",
    "hidden": "скрытый",
    "secret": "секрет",
    "note": "записка",
    "document": "документ",
    "file": "файл",
    "folder": "папка",
    "photo": "фото",
    "blood": "кровь",
    "danger": "опасность",
    "warning": "предупреждение",
    "careful": "осторожно",
    "carefully": "осторожно",
    "quickly": "быстро",
    "slowly": "медленно",
    "left": "лево",
    "right": "право",
    "forward": "вперёд",
    "back": "назад",
    "up": "вверх",
    "down": "вниз",
    "yes": "да",
    "no": "нет",
    "confirm": "подтвердить",
    "cancel": "отмена",
    "accept": "принять",
    "decline": "отклонить",
    "retry": "повторить",
    "skip": "пропустить",
    "next": "далее",
    "previous": "назад",
    "chapter": "глава",
    "mission": "миссия",
    "objective": "цель",
    "quest": "задание",
    "reward": "награда",
    "damage": "урон",
    "armor": "броня",
    "shield": "щит",
    "potion": "зелье",
    "heal": "лечение",
    "dead": "мёртв",
    "alive": "жив",
    "boss": "босс",
    "village": "деревня",
    "castle": "замок",
    "house": "дом",
    "room": "комната",
    "basement": "подвал",
    "attic": "чердак",
    "street": "улица",
    "path": "тропа",
    "bridge": "мост",
    "gate": "ворота",
    "wall": "стена",
    "window": "окно",
    "stairs": "лестница",
    "ladder": "лестница",
    "elevator": "лифт",
    "switch": "переключатель",
    "button": "кнопка",
    "handle": "ручка",
    "drawer": "ящик",
    "cabinet": "шкаф",
    "chest": "сундук",
    "box": "коробка",
    "bag": "сумка",
    "money": "деньги",
    "gold": "золото",
    "silver": "серебро",
    "crystal": "кристалл",
    "herb": "трава",
    "medicine": "лекарство",
    "bandage": "бинт",
    "bullet": "пуля",
    "shell": "гильза",
    "knife": "нож",
    "gun": "пистолет",
    "rifle": "винтовка",
    "shotgun": "дробовик",
    "grenade": "граната",
    "flashlight": "фонарик",
    "battery": "батарейка",
    "fuse": "предохранитель",
    "code": "код",
    "password": "пароль",
    "puzzle": "головоломка",
    "solve": "решить",
    "rotate": "повернуть",
    "turn": "повернуть",
    "insert": "вставить",
    "remove": "убрать",
    "equip": "экипировать",
    "unequip": "снять",
    "drop": "выбросить",
    "pick": "подобрать",
    "grab": "схватить",
    "hold": "удерживать",
    "release": "отпустить",
    "break": "сломать",
    "fix": "починить",
    "crafted": "создано",
    "required": "требуется",
    "missing": "отсутствует",
    "empty": "пусто",
    "full": "полно",
    "new": "новый",
    "old": "старый",
    "broken": "сломан",
    "strong": "сильный",
    "weak": "слабый",
    "fast": "быстрый",
    "slow": "медленный",
    "dark": "тёмный",
    "light": "свет",
    "fire": "огонь",
    "water": "вода",
    "ice": "лёд",
    "poison": "яд",
    "acid": "кислота",
    "electric": "электрический",
    "explosive": "взрывчатый",
    "silent": "тихий",
    "loud": "громкий",
    "help": "помощь",
    "hint": "подсказка",
    "tutorial": "обучение",
    "difficulty": "сложность",
    "easy": "лёгкий",
    "normal": "нормальный",
    "hard": "сложный",
    "nightmare": "кошмар",
    "survivor": "выживший",
    "monster": "монстр",
    "creature": "существо",
    "infected": "заражённый",
    "zombie": "зомби",
    "ghost": "призрак",
    "vampire": "вампир",
    "werewolf": "оборотень",
    "witch": "ведьма",
    "magic": "магия",
    "spell": "заклинание",
    "ritual": "ритуал",
    "sacrifice": "жертва",
    "bloodline": "род",
    "family": "семья",
    "daughter": "дочь",
    "father": "отец",
    "mother": "мать",
    "brother": "брат",
    "sister": "сестра",
    "friend": "друг",
    "ally": "союзник",
    "stranger": "незнакомец",
    "mayor": "мэр",
    "lord": "лорд",
    "lady": "леди",
    "duke": "герцог",
    "count": "граф",
    "dungeon": "подземелье",
    "crypt": "склеп",
    "grave": "могила",
    "cemetery": "кладбище",
    "church": "церковь",
    "altar": "алтарь",
    "chapel": "часовня",
    "factory": "завод",
    "mine": "шахта",
    "lab": "лаборатория",
    "research": "исследование",
    "experiment": "эксперимент",
    "sample": "образец",
    "virus": "вирус",
    "vaccine": "вакцина",
    "antidote": "антидот",
    "escape": "побег",
    "survive": "выжить",
    "kill": "убить",
    "defeat": "победить",
    "victory": "победа",
    "game over": "игра окончена",
    "checkpoint": "контрольная точка",
    "autosave": "автосохранение",
}


class OfflineDictionary:
    """
    Local glossary:
    - core EN→RU seed (bundled / data/en_ru_core.json)
    - user pairs for any language pair (data/user_dict.json), key: "src|tgt|word"
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._core = self._load_core()
        self._user = self._load_user()

    def _load_core(self) -> dict[str, str]:
        for path in (CORE_PATH, _BUNDLED_CORE):
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    core = {str(k).lower(): str(v) for k, v in data.items()}
                    # Ensure editable copy under user data/
                    if path != CORE_PATH and not CORE_PATH.exists():
                        safe_save_json(CORE_PATH, data, indent=2)
                    return core
            except (OSError, json.JSONDecodeError):
                continue
        # Write seed for user editing
        safe_save_json(CORE_PATH, _SEED_EN_RU, indent=2)
        return dict(_SEED_EN_RU)

    def _load_user(self) -> dict[str, str]:
        if not USER_PATH.exists():
            return {}
        try:
            data = json.loads(USER_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save_user(self) -> None:
        safe_save_json(USER_PATH, self._user, indent=2)


    @staticmethod
    def _pair_key(source: str, target: str, word: str) -> str:
        return f"{source.lower()}|{target.lower()}|{word.casefold().strip()}"

    def lookup(self, word: str, source: str, target: str) -> str | None:
        word = (word or "").strip()
        if not word:
            return None
        with self._lock:
            # user overrides
            uk = self._pair_key(source, target, word)
            if uk in self._user:
                return self._user[uk]
            # core EN→RU
            if source.lower().startswith("en") and target.lower().startswith("ru"):
                hit = self._core.get(word.casefold())
                if hit:
                    return hit
                # multi-word phrase in core
                hit = self._core.get(word.casefold())
                return hit
        return None

    def remember(
        self,
        word: str,
        translation: str,
        source: str,
        target: str,
    ) -> None:
        word = (word or "").strip()
        translation = (translation or "").strip()
        if not word or not translation:
            return
        if " " in word and len(word) > 40:
            return
        with self._lock:
            self._user[self._pair_key(source, target, word)] = translation
            # soft cap
            if len(self._user) > 5000:
                # drop oldest-ish: first keys
                for k in list(self._user.keys())[:500]:
                    del self._user[k]
            self._save_user()

    def size(self) -> tuple[int, int]:
        with self._lock:
            return len(self._core), len(self._user)
