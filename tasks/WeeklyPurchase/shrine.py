# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

from module.base.timer import Timer
from module.logger import logger

from tasks.GameUi.page import page_summon
from tasks.GameUi.game_ui import GameUi
from tasks.WeeklyPurchase.assets import WeeklyPurchaseAssets
from tasks.WeeklyPurchase.config import Shrine as ConfigShrine

# 每档价格，单位御灵券（金币不能用于神龛）
BLACK_PRICE = 1500
WHITE_FIVE_PRICE = 1200
WHITE_FOUR_PRICE = 200
# 详情弹窗的打开/关闭等待上限
OPEN_TIMEOUT = 6
CLOSE_TIMEOUT = 6
# 购买后等待奖励弹窗
REWARD_APPEAR_TIMEOUT = 3
REWARD_DISMISS_TIMEOUT = 6


class Shrine(GameUi, WeeklyPurchaseAssets):

    def execute_shrine(self, con: ConfigShrine):
        logger.hr('Start Shrine')
        if not con.enable:
            logger.info('Shrine is disabled')
            return
        self.goto_page(page_summon)

        while 1:
            self.screenshot()
            if self.appear(self.I_S_NEXT_PERIOD):
                break
            if self.appear_then_click(self.I_S_SUMMON_TO_SHRINE, interval=2):
                continue
        logger.info('Enter Shrine')
        time.sleep(0.5)
        if con.black_daruma:
            self.shrine_black_daruma()
        if con.white_daruma_five:
            self.shrine_white_five()
        if con.white_daruma_four:
            self.shrine_white_four()

    def shrine_check_money(self, mix: int) -> bool:
        self.screenshot()
        current = self.O_TT_TOTOL.ocr(self.device.image)
        if not isinstance(current, int):
            logger.warning('OCR current money failed')
            return False
        if current >= mix:
            logger.info(f'Money is enough, totem pass: {current}')
            return True
        logger.info(f'Money is not enough, totem pass: {current}, need: {mix}')
        return False

    def _open_detail(self, card) -> bool:
        """
        商品卡片一旦兑换过就被横幅盖住，图片匹配不上，所以匹配到就说明还能买；
        匹配不到直接跳过，不盲点坐标（不同期神龛的卡片位置会变）
        """
        self.screenshot()
        if not self.appear(card):
            logger.info(f'{card.name} is not purchasable')
            return False
        if self.ui_click_until_appear_or_timeout(card, self.I_S_POPUP, interval=1, timeout=OPEN_TIMEOUT):
            return True
        logger.warning(f'Open detail failed: {card.name}')
        return False

    def _close_detail(self) -> bool:
        """
        点弹窗外空白关闭详情，带超时与点击次数上限，避免连点触发 GameTooManyClickError
        """
        if self.ui_click_until_disappear(self.I_S_POPUP, click_target=self.C_S_POPUP_CLOSE,
                                         timeout=CLOSE_TIMEOUT, max_clicks=3, confirm_frames=2):
            return True
        logger.warning('Close detail failed')
        return False

    def _wait_reward(self) -> bool:
        """
        购买后等待获得奖励弹窗，只点奖励弹窗本身，不盲点页面
        """
        timer = Timer(REWARD_APPEAR_TIMEOUT)
        timer.start()
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                break
        else:
            logger.warning('Reward popup not shown')
            return False

        timer = Timer(REWARD_DISMISS_TIMEOUT)
        timer.start()
        while not timer.reached():
            self.screenshot()
            self.ui_reward_appear_click()
            if not self.appear(self.I_UI_REWARD, threshold=0.6):
                logger.info('Get reward success')
                return True
        logger.warning('Reward popup not dismissed')
        return False

    def _buy(self) -> bool:
        """
        点击价格条即购买，随后等奖励弹窗确认真的买到了
        """
        self.click(self.I_S_BUY_BTN)
        if not self._wait_reward():
            logger.warning('Buy reward not shown, skip')
            self._close_detail()
            return False
        self._close_detail()
        return True

    def shrine_black_daruma(self):
        logger.hr('Shrine black daruma', 2)
        if not self.shrine_check_money(BLACK_PRICE):
            return
        if not self._open_detail(self.I_S_BLACK):
            return
        self._buy()

    def shrine_white_five(self):
        logger.hr('Shrine white five', 2)
        if not self.shrine_check_money(WHITE_FIVE_PRICE):
            return
        if not self._open_detail(self.I_S_WHITE_FIVE):
            return
        self._buy()

    def shrine_white_four(self):
        logger.hr('Shrine white four', 2)
        if not self.shrine_check_money(WHITE_FOUR_PRICE):
            return
        if not self._open_detail(self.I_S_WHITE_FOUR):
            return
        self._buy()


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = Shrine(c, d)

    t.execute_shrine(t.config.model.weekly_purchase.shrine)
