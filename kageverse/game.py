import json, random, time
from .db import Database
from .content import Content
from .services.core import LogService, PlayerService
from .services.character import RaceService, VillageService
from .services.items import ItemService, InventoryService, JutsuService
from .services.battle import BossService
from .services.req import ReqService
from .services.power import EyeService, BeastService
from .services.raid import RewardService
from .services.social import EconomyService23, MissionService23, GovService, WarService, BandService
from .services.endgame import (CharacterService4, CombatService4, PvpService4, SeasonService4, RaidService4,
                               EndgameService, TenfoldService)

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
        self.chars = CharacterService4(self)
        self.items = ItemService(self)
        self.inventory = InventoryService(self)
        self.economy = EconomyService23(self)
        self.jutsu = JutsuService(self)
        self.missions = MissionService23(self)
        self.bosses = BossService(self)
        self.combat = CombatService4(self)
        # phase 2: power systems
        self.req = ReqService(self)
        self.rewards = RewardService(self)
        self.eyes = EyeService(self)
        self.beasts = BeastService(self)
        self.raids = RaidService4(self)
        # phase 3: social / competitive
        self.seasons = SeasonService4(self)
        self.pvp = PvpService4(self)
        self.gov = GovService(self)
        self.wars = WarService(self)
        self.bands = BandService(self)
        # phase 4: endgame
        self.endgame = EndgameService(self)
        self.tenfold = TenfoldService(self)

    def now(self):
        return int(self._now())

    def day(self):
        return self.now() // 86400
