import time
from typing import Callable

from module.exception import TaskEnd
from module.logger import logger
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.SixRealms.pure_buddha.base_pure_buddha import BasePureBuddha
import tasks.SixRealms.pure_buddha.page as pages


class PureBuddha(BasePureBuddha):
    """净佛刹：非战斗岛屿直接离开，尽快进入 BOSS。"""

    def _default_detect_categories(self) -> set[str]:
        categories = super()._default_detect_categories()
        categories.add("six_realms")
        categories.add("pure_buddha")
        return categories

    @property
    def pb_page_handle_dict(self) -> dict[pages.Page, Callable]:
        return {
            pages.page_pure_buddha_realm: self.run_on_pb,
            pages.page_pb_prepare: lambda: self.goto_page(pages.page_pb_main),
            pages.page_pb_main: self.run_on_pb_main,
            pages.page_pb_shop_land: self.run_on_pb_shop_land,
            pages.page_pb_mistery_land: self.run_on_pb_mistery_land,
            pages.page_pb_temper_land: self.run_on_pb_temper_land,
            pages.page_pb_chaos_land: self.run_on_pb_chaos,
            pages.page_pb_battle_land: self.run_on_pb_battle,
            pages.page_pb_challenge: self.run_on_pb_challenge,
            pages.page_pb_boss: self.run_on_pb_boss,
            pages.page_battle_prepare: self.run_on_pb_challenge,
            pages.page_battle: self.run_on_pb_challenge,
            pages.page_battle_result: self.run_on_pb_challenge,
            pages.page_reward: lambda: self.click(pages.reward_random_click(), interval=1.2),
        }

    def run(self):
        self.before_run()
        logger.hr('Pure Buddha', 1)
        while True:
            self.screenshot()
            current_page = self.get_current_page()
            if current_page is None:
                time.sleep(0.5)
                continue
            handle = self.pb_page_handle_dict.get(current_page, None)
            if handle is None:
                self.goto_page(pages.page_pure_buddha_realm)
                continue
            try:
                handle()
            except TaskEnd:
                break
        logger.info('Pure Buddha task ended')

    def run_on_pb(self):
        """净佛刹入口"""
        self.appear_then_click(self.I_PB_START, interval=1)

    def run_on_pb_main(self):
        """主地图：淬炼 > 宁息 > 神秘 > 混沌 > 鏖战"""
        islands = [self.I_PB_LAND_TEMPER, self.I_PB_LAND_SHOP, self.I_PB_LAND_MYSTERY,
                   self.I_PB_LAND_CHAOS, self.I_PB_LAND_FIRE]
        self.choose_and_enter_island(islands)

    def run_on_pb_shop_land(self):
        """宁息之屿：点右下角离开，不等页面，交给主循环重新认页（回合结束会直接跳 BOSS 页）"""
        self.appear_then_click(self.I_PB_LAND_EXIT, interval=1)

    def run_on_pb_temper_land(self):
        """淬炼之屿：点右下角离开"""
        self.appear_then_click(self.I_PB_LAND_EXIT, interval=1)

    def run_on_pb_mistery_land(self):
        """神秘之屿：点左上返回"""
        self.appear_then_click(GlobalGameAssets.I_UI_BACK_BLUE, interval=1)

    def run_on_pb_chaos(self):
        """混沌：没有精英标志就是宝箱，点右下角离开"""
        logger.hr('chaos land')
        if not self.appear(self.I_PB_ELITE_FLAG):
            self.goto_page(pages.page_pb_main)
            return
        self.ui_click(self.C_NPC_FIRE_CENTER, self.I_PB_BATTLE_FIRE, interval=0.8)
        if self.enter_battle(self.I_PB_BATTLE_FIRE):
            self.run_general_battle(battle_key="elite", exit_matcher=pages.pb_battle_exit)

    def run_on_pb_battle(self):
        """鏖战普通怪"""
        logger.hr('fire land')
        self.ui_click(self.C_NPC_FIRE_RIGHT, self.I_PB_BATTLE_FIRE, interval=0.8)
        if self.enter_battle(self.I_PB_BATTLE_FIRE):
            self.run_general_battle(battle_key="normal", exit_matcher=pages.pb_battle_exit)

    def run_on_pb_challenge(self):
        if self.enter_battle(self.I_PB_BATTLE_FIRE):
            self.run_general_battle(battle_key="normal", exit_matcher=pages.pb_battle_exit)

    def run_on_pb_boss(self):
        logger.hr('boss')
        if self.enter_battle(self.I_PB_BATTLE_FIRE, boss_unlock=self.I_BOSS_TEAM_UNLOCK,
                             boss_lock=self.I_BOSS_TEAM_LOCK):
            self.run_general_battle(battle_key="boss", exit_matcher=pages.page_pure_buddha_realm)
            raise TaskEnd
