# This Python file uses the following encoding: utf-8
import re

from module.base.timer import Timer
from module.logger import logger
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_lineup_helper
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.WeeklyPurchase.assets import WeeklyPurchaseAssets
from tasks.WeeklyPurchase.config import Charisma as CharismaConfig


class CharismaObtain(GameUi, WeeklyPurchaseAssets):
    """通过阵容助手社区赠送晴明扇，自动拉满本周魅力值。"""

    WEEKLY_CHARISMA_LIMIT = 1460
    OCR_CHAR_REPLACEMENTS = (
        ('O', '0'), ('o', '0'), ('D', '0'),
        ('I', '1'), ('l', '1'),
        ('S', '5'), ('B', '8'),
    )

    def execute_charisma_obtain(self, con: CharismaConfig = None):
        if con is None:
            con = self.config.weekly_purchase.charisma
        if not con.auto_obtain:
            logger.info('Charisma obtain is disabled')
            return

        logger.hr('Start charisma obtain', 1)
        self.goto_page(page_lineup_helper)
        if not self._enter_community():
            logger.warning('Charisma obtain: failed to enter community page')
            return
        if not self._open_gift_panel():
            logger.warning('Charisma obtain: failed to open gift panel')
            return

        try:
            self._obtain_charisma()
        finally:
            self._close_gift_panel()

    def _enter_community(self) -> bool:
        timer = Timer(5).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_CO_COMMUNITY_CHECK):
                return True
            if self.appear_then_click(self.I_CO_COMMUNITY_TAB, interval=1):
                continue
            if timer.reached():
                return False

    def _open_gift_panel(self) -> bool:
        timer = Timer(6).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_CO_GIFT_PANEL_CHECK):
                return True
            if self.appear_then_click(self.I_CO_GIFT_ENTRY, interval=1):
                continue
            if timer.reached():
                return False

    @classmethod
    def _parse_weekly_charisma(cls, text: str):
        for old, new in cls.OCR_CHAR_REPLACEMENTS:
            text = text.replace(old, new)
        numbers = [int(x) for x in re.findall(r'\d+', text)]
        if len(numbers) == 2:
            obtained, pending, total = numbers[0], 0, numbers[1]
        elif len(numbers) == 3:
            obtained, pending, total = numbers
        else:
            return None
        if total != cls.WEEKLY_CHARISMA_LIMIT:
            return None
        if obtained < 0 or pending < 0 or obtained > total or obtained + pending > total:
            return None
        return obtained, pending, total

    def _read_weekly_charisma(self):
        """宽 ROI 整行 OCR：整行会随数字位数左右移动，按文本解析而不是固定数字坐标。"""
        results = self.O_CO_WEEKLY_OBTAIN.detect_and_ocr(self.device.image)
        if not results:
            return None, ''
        results = sorted(results, key=lambda result: float(result.box[:, 0].min()))
        text = ''.join(result.ocr_text for result in results)
        return self._parse_weekly_charisma(text), text

    def _wait_weekly_charisma(self, predicate, timeout: float = 3.0):
        timer = Timer(timeout).start()
        last_text = ''
        last_state = None
        while 1:
            self.screenshot()
            last_state, last_text = self._read_weekly_charisma()
            if last_state is not None and predicate(last_state):
                logger.info(
                    'Charisma obtain: weekly state '
                    f'{last_state[0]}(+{last_state[1]})/{last_state[2]}, text="{last_text}"'
                )
                return last_state
            if timer.reached():
                logger.warning(
                    f'Charisma obtain: weekly OCR failed, text="{last_text}", state={last_state}'
                )
                return None

    def _obtain_charisma(self) -> bool:
        state = self._wait_weekly_charisma(lambda s: True)
        if state is None:
            logger.warning('Charisma obtain: weekly charisma OCR failed, skip')
            return False
        obtained, pending, total = state
        if obtained >= total:
            logger.info(f'Charisma obtain: weekly charisma already full ({obtained}/{total})')
            return True

        if not self._select_fan():
            logger.warning('Charisma obtain: failed to select Qingming fan')
            return False
        if not self._max_quantity():
            logger.warning('Charisma obtain: failed to max gift quantity')
            return False

        logger.info('Charisma obtain: send gift and handle reward')
        self.ui_get_reward(self.I_CO_GIFT_SEND, click_interval=1)
        state = self._wait_weekly_charisma(lambda s: s[0] >= s[2], timeout=4.0)
        if state is None:
            logger.warning('Charisma obtain: weekly charisma full state not confirmed after gifting')
            return False
        logger.info(
            f'Charisma obtain: weekly charisma full '
            f'{state[0]}(+{state[1]})/{state[2]}'
        )
        return True

    def _click_rule(self, rule, timeout: float = 4.0) -> bool:
        timer = Timer(timeout).start()
        while 1:
            self.screenshot()
            if self.appear_then_click(rule, interval=1):
                return True
            if timer.reached():
                return False

    def _select_fan(self) -> bool:
        for _ in range(2):
            if not self._click_rule(self.I_CO_GIFT_QINGMINGFAN):
                logger.warning('Charisma obtain: Qingming fan not found')
                return False
            state = self._wait_weekly_charisma(lambda s: s[1] > 0, timeout=3.0)
            if state is not None:
                logger.info(
                    f'Charisma obtain: Qingming fan selected '
                    f'{state[0]}(+{state[1]})/{state[2]}'
                )
                return True
        return False

    def _max_quantity(self) -> bool:
        for _ in range(2):
            if not self._click_rule(self.I_CO_GIFT_MAX):
                logger.warning('Charisma obtain: max quantity button not found')
                return False
            state = self._wait_weekly_charisma(
                lambda s: s[0] + s[1] == s[2], timeout=3.0
            )
            if state is not None:
                logger.info(
                    f'Charisma obtain: gift quantity maxed '
                    f'{state[0]}(+{state[1]})/{state[2]}'
                )
                return True
        return False

    def _close_gift_panel(self) -> bool:
        timer = Timer(6).start()
        while 1:
            self.screenshot()
            if not self.appear(self.I_CO_GIFT_PANEL_CHECK):
                logger.info('Charisma obtain: gift panel closed')
                return True
            if self.appear_then_click(GlobalGameAssets.I_UI_BACK_RED, interval=1):
                continue
            if timer.reached():
                logger.warning('Charisma obtain: failed to close gift panel')
                return False


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('日常1')
    d = Device(c)
    t = CharismaObtain(c, d)
    t.execute_charisma_obtain()