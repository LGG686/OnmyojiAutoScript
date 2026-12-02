# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re
from time import sleep
from datetime import timedelta, datetime, time
from cached_property import cached_property

import numpy as np

from module.exception import TaskEnd
from module.logger import logger
from module.base.timer import Timer

from tasks.GameUi.page import page_main, page_mall
from tasks.GameUi.game_ui import GameUi
from tasks.WeeklyPurchase.mall.friendship_points import FriendshipPoints
from tasks.MysteryShop.config import MysteryShop, ShopConfig
from tasks.MysteryShop.assets import MysteryShopAssets
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.GeneralInvite.config_invite import InviteConfig

# 货架分屏扫描：首屏 + 最多两次上滑
SHOP_SCAN_MAX = 3
# 上滑前后的画面平均差，低于该值认为已经滑到底
SHOP_SCROLL_STOP = 2.0
# 切换好友的点击上限：点 3 次还没换到下一个好友就放弃本轮
NEXT_FRIEND_MAX = 3

class ScriptTask(FriendshipPoints, MysteryShopAssets, GeneralInvite):

    def run(self):
        day_of_week = self.start_time.weekday()
        if day_of_week != 2 and day_of_week != 5:
            logger.warning('Today is not MysteryShop day')
            self.next_time(False)
        self.goto_page(page_mall)
        self.ui_click(self.I_ME_ENTER, self.I_MS_SHARE)
        logger.info('Enter MysteryShop')
        con = self.config.mystery_shop
        self.share(con.invite_config)
        while 1:
            if not self.run_shop(con.shop_config):
                logger.info('Friend shop is locked, switch to next friend')
            if not self.next_one():
                break
        self.shop_reward()
        logger.info('Exit MysteryShop')
        self.back_mall()


        self.next_time(True)

    def next_one(self):
        """
        切换下一个好友的商店
        :return:
        """
        self.screenshot()
        if not self.appear(self.I_MS_NEXT):
            sleep(0.5)
            self.screenshot()
            if self.appear(self.I_MS_NEXT):
                pass
            else:
                logger.info('No next friend')
                return False

        own_page = self.appear(self.I_MS_SHARE)
        if own_page:
            while 1:
                self.screenshot()
                if not self.appear(self.I_MS_SHARE):
                    break
                if self.appear_then_click(self.I_MS_NEXT, interval=1):
                    continue
            logger.info('Switch to next friend')
            return True

        present_friend = self.O_MS_FRIEND.ocr(self.device.image)
        for _ in range(NEXT_FRIEND_MAX):
            if self.appear_then_click(self.I_MS_NEXT, interval=2.5):
                sleep(1.5)
            self.screenshot()
            next_friend = self.O_MS_FRIEND.ocr(self.device.image)
            if present_friend != next_friend:
                logger.info('Switch to next friend')
                return True
        logger.warning('Can not switch to next friend, give up')
        return False



    def run_shop(self, shop_config: ShopConfig = None) -> bool:
        """
        在当前的商店进行购买：分屏扫描，买完一屏再上滑，最多 SHOP_SCAN_MAX 屏
        :return: False 表示这间商店打不开（例如与店主羁绊不够），调用方应直接换下一个好友
        """
        for scan in range(SHOP_SCAN_MAX):
            if not self._buy_on_screen(shop_config):
                return False
            if scan == SHOP_SCAN_MAX - 1:
                break
            self.screenshot()
            prev = self.device.image.copy()
            self.swipe(self.S_SHOP_DOWN)
            sleep(1)
            self.screenshot()
            diff = np.abs(prev.astype(np.int16) - self.device.image.astype(np.int16)).mean()
            if diff < SHOP_SCROLL_STOP:
                logger.info('Shop has reached bottom')
                break
        return True

    def _buy_on_screen(self, shop_config: ShopConfig = None) -> bool:
        """
        把当前一屏里能买的都买掉
        :return: False 表示商品详情点不开（与店主羁绊不够），这一屏不用再买
        """
        if shop_config.mystery_amulet:
            if not self._buy_one_until_done(self.I_MS_BLUE, self.I_MS_CHECK_BLUE, 85):
                return False
        if shop_config.black_daruma_scrap:
            if not self._buy_one_until_done(self.I_MS_BLACK, self.I_MS_CHECK_BLACK, 60):
                return False
        if shop_config.shop_kaiko_3:
            if not self._buy_one_until_done(self.I_MS_TAIKO_3, self.I_MS_CHECK_TAIKO_3, 45):
                return False
        if shop_config.shop_kaiko_4:
            if not self._buy_one_until_done(self.I_MS_TAIKO_4, self.I_MS_CHECK_TAIKO_4, 80):
                return False
        return True

    def _buy_one_until_done(self, buy_button, buy_check, buy_money: int) -> bool:
        """
        反复买同一个商品直到买不了
        :return: False 表示详情打不开（与店主羁绊不够）
        """
        while 1:
            result = self.buy_mall_one(buy_button=buy_button, buy_check=buy_check,
                                       money_ocr=self.O_MALL_RESOURCE_5, buy_money=buy_money,
                                       buy_click=self.I_BUY_JADE)
            if result is None:
                logger.warning('Shop can not be opened, skip this friend')
                return False
            if not result:
                return True

    def share(self, invite_config: InviteConfig = None):
        logger.hr('Share', 3)
        if len(invite_config.friend_list_v) == 0:
            logger.info('Share is disabled')
            return
        self.ui_click(self.I_MS_SHARE, self.I_INVITE_ENSURE)
        self.invite_friends(invite_config, False, self.I_INVITE_ENSURE)

    def shop_reward(self):
        logger.info('Shop reward')
        self.screenshot()
        number = self.O_MS_RECORDS.ocr(self.device.image)
        if not isinstance(number, int):
            logger.warning('No shop reward')
            return
        logger.info(f'Shop reward {number}')
        if number >= 3:
            self.ui_get_reward(self.I_MS_REWARD_3)
            sleep(0.5)
        if number >= 5:
            self.ui_get_reward(self.I_MS_REWARD_5)
            sleep(0.5)
        if number >= 10:
            self.ui_get_reward(self.I_MS_REWARD_10)
            sleep(0.5)
        logger.info('Shop reward done')

    def next_time(self, success: bool = True):
        """
        重写
        """
        target_time: time = self.config.mystery_shop.shop_config.time_of_mystery
        target_time: timedelta = timedelta(hours=target_time.hour, minutes=target_time.minute,
                                           seconds=target_time.second)
        if target_time == time(hour=0, minute=0, second=0):
            if success:
                self.set_next_run(task='MysteryShop', success=True, finish=True)
            else:
                self.set_next_run(task='MysteryShop', success=False, finish=True)
            raise TaskEnd('MysteryShop')
        now = datetime.now()
        day_of_week = now.weekday()
        now_datetime = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if 2 <= day_of_week <= 4:
            # 如果现在是周三和周五之间，那就设定下一次为这周六（hour=0, minute=0, second=0）+ target_time
            next_time = now_datetime + timedelta(days=5 - day_of_week) + target_time
        elif 5 <= day_of_week <= 6 or 0 <= day_of_week <= 1:
            # 如果现在是周六和周一之间，那就设定下一次为下周三（hour=0, minute=0, second=0）+ target_time
            next_time = now_datetime + timedelta(days=6 - day_of_week + 3) + target_time
        else:
            next_time = now_datetime + timedelta(days=2 - day_of_week) + target_time
            logger.warning('Now is not in the time of mystery shop')
        self.set_next_run(task='MysteryShop', target=next_time)
        raise TaskEnd('MysteryShop')


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()

    # t.run_shop(t.config.mystery_shop.shop_config)
    t.run()


