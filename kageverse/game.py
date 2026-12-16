import json, random, time
from .db import Database
from .content import Content
from .services.core import LogService, PlayerService
from .services.character import CharacterService, RaceService, VillageService
from .services.items import ItemService, InventoryService, EconomyService, JutsuService
from .services.battle import BossService, CombatService
from .services.mission import MissionService

class Game:
    """Service container (composition root). Services talk to each other only through this."""
    def __init__(self, db_path=":memory:", data_dir=None, now=None, rng=None):
        self.content = Content(data_dir)
        self.cfg = self.content.settings
        self.db = Database(db_path)
        self._now = now or time.time
        self.rng = rng or random.Random()
        self.log = LogService(self)
        self.players = PlayerService(self)
        self.races = RaceService(self)
        self.villages = VillageService(self)
        self.chars = CharacterService(self)
        self.items = ItemService(self)
        self.inventory = InventoryService(self)
        self.economy = EconomyService(self)
        self.jutsu = JutsuService(self)
        self.missions = MissionService(self)
        self.bosses = BossService(self)
        self.combat = CombatService(self)

    def now(self):
        return int(self._now())

    def day(self):
        return self.now() // 86400
