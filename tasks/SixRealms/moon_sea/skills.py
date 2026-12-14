import time
import re

from cached_property import cached_property

from module.logger import logger
from module.base.timer import Timer
from tasks.base_task import BaseTask
from tasks.SixRealms.assets import SixRealmsAssets


class MoonSeaSkills(BaseTask, SixRealmsAssets):

    cnt_skill101 = 0
    cnt_skill02 = 0

    def in_main(self, screenshot: bool = False):
        if screenshot:
            self.screenshot()
        if self.appear(self.I_M_STORE):
            return True
        if self.appear(self.I_M_STORE_ACTIVITY):
            return True
        if self.appear(self.I_BOSS_FIRE):
            return True
        return False

    def battle_lock_team(self):
        self.ui_click(self.I_BATTLE_TEAM_UNLOCK, self.I_BATTLE_TEAM_LOCK)
        return

    def island_battle(self):
        # 小怪战斗
        self.screenshot()
        while 1:
            self.screenshot()
            if self.appear(self.I_SKILL_REFRESH):
                break
            if self.appear(self.I_COIN):
                break
            if self.appear(self.I_SELECT_SHIKIGAMI_AND_CONFIRM):
                self.select_shikigami_and_confirm()
                continue
            if self.appear_then_click(self.I_NPC_FIRE, interval=1):
                self.device.stuck_record_clear()
                self.device.stuck_record_add('BATTLE_STATUS_S')
                continue
        self.device.stuck_record_clear()

    @cached_property
    def selects_button(self):
        return [
            self.I_SELECT_0,
            self.I_SELECT_1,
            self.I_SELECT_2,
            self.I_SELECT_3,
        ]

    def _can_refresh_skill(self):
        """Return None when the refresh count cannot be read reliably."""
        coin = self.O_COIN_NUM.ocr(self.device.image)
        if coin < 50:
            return False
        text = self.O_SKILL_REFRESH.ocr(self.device.image)
        matches = re.search(r"剩\d+次", text or "")
        if not matches:
            logger.warning('Cannot read skill refresh count')
            return None
        refresh_time = int(matches.group()[1])
        logger.info(f'Refresh time: {refresh_time}')
        return refresh_time > 0

    def _select_skill(self) -> int:
        self.screenshot()
        self.wait_until_stable(self.I_SELECT_3)
        select = 3  # 从0开始计数
        button = None
        self._selected_skill = None
        # 优先选择柔风
        if button is None and self.appear(self.I_SKILL101):
            self.cnt_skill101 += 1
            logger.info(f'Skill 101 level: {self.cnt_skill101}')
            button = self.I_SKILL101
        # elif button is None and self.appear(self.I_SKILL102):
        #     button = self.I_SKILL102
        # elif button is None and self.appear(self.I_SKILL103):
        #     button = self.I_SKILL103
        # elif button is None and self.appear(self.I_SKILL104):
        #     button = self.I_SKILL104
        elif button is None and self.appear(self.I_SKILL105):
            # 洞察首次必选；已获取后，柔风达到4级、金币不足或刷新次数耗尽时也可选择。
            if (
                self.cnt_skill02 == 0
                or self.cnt_skill101 >= 4
                or self._can_refresh_skill() is False
            ):
                button = self.I_SKILL105
        if button is not None:
            x, y = button.front_center()
            if x < 360:
                select = 0
            elif 360 <= x < 640:
                select = 1
            elif 640 <= x < 960:
                select = 2
            else:
                select = 3
        self._selected_skill = button
        logger.info(f'Select {select}')
        return select

    def select_skill(self, refresh: bool = False):
        # 战斗结束后选技能
        logger.info('Start select skill')

        while 1:
            self.screenshot()
            if self.in_main():
                break

            if self.appear(self.I_UI_CONFIRM):
                self.ui_click_until_disappear(self.I_UI_CONFIRM)

            if self.appear(self.I_SKILL_REFRESH) and self.appear(self.I_SELECT_3) and not self.appear(self.I_COIN2):
                select = self._select_skill()
                # 如果没有柔风并且钱够并且还有刷新次数
                if refresh and select == 3 and self.cnt_skill101 < 5 and self._can_refresh_skill() is True:
                    logger.info('Refresh skill')
                    self.appear_then_click(self.I_SKILL_REFRESH)
                    self.wait_until_stable(self.I_UI_CONFIRM, timeout=Timer(2))
                    self.appear_then_click(self.I_UI_CONFIRM)
                    self.wait_animate_stable(self.C_MAIN_ANIMATE_KEEP, timeout=1)
                    continue
                if self.appear_then_click(self.selects_button[select]):
                    if self._selected_skill is self.I_SKILL105:
                        self.cnt_skill02 += 1
                        logger.info(f'Skill 105 level: {self.cnt_skill02}')
                    self.wait_animate_stable(self.C_MAIN_ANIMATE_KEEP, timeout=2)
                    continue
            if self.appear_then_click(self.I_COIN, action=self.C_UI_REWARD, interval=1.5):
                continue


