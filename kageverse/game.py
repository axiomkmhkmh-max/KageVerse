import json, random, time
from .db import Database
from .content import Content
from .services.core import LogService, PlayerService
from .services.character import RaceService, VillageService
from .services.items import ItemService, InventoryService, JutsuService
from .services.battle import BossService, CombatService
from .services.req import ReqService
from .services.power import CharacterService23, EyeService, BeastService
from .services.raid import RaidService, RewardService
from .services.pvp import SeasonService, PvpService
from .services.social import EconomyService23, MissionService23, GovService, WarService, BandService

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
        self.chars = CharacterService23(self)
        self.items = ItemService(self)
        self.inventory = InventoryService(self)
        self.economy = EconomyService23(self)
        self.jutsu = JutsuService(self)
        self.missions = MissionService23(self)
        self.bosses = BossService(self)
        self.combat = CombatService(self)
        # phase 2: power systems
        self.req = ReqService(self)
        self.rewards = RewardService(self)
        self.eyes = EyeService(self)
        self.beasts = BeastService(self)
        self.raids = RaidService(self)
        # phase 3: social / competitive
        self.seasons = SeasonService(self)
        self.pvp = PvpService(self)
        self.gov = GovService(self)
        self.wars = WarService(self)
        self.bands = BandService(self)

    def now(self):
        return int(self._now())

    def day(self):
        return self.now() // 86400
