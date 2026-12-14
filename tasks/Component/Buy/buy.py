# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

from tasks.GameUi.page import random_click
from typing import Union

from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.atom.click import RuleClick
from module.logger import logger
from module.base.timer import Timer

from tasks.base_task import BaseTask
from tasks.Component.Buy.assets import BuyAssets

# 购买按钮的点击间隔、点击次数上限与整体超时（点不到时尽快退出，避免无限循环与连点报错）
BUY_CLICK_INTERVAL = 2.8
BUY_CLICK_MAX = 8
BUY_TIMEOUT = 30
# 点开商品详情的点击上限：点 3 次还没出现弹窗，说明打不开（例如与店主的羁绊不够），直接跳过
BUY_OPEN_MAX = 3


class Buy(BaseTask, BuyAssets):

    def buy_one(self, start_click: Union[RuleImage, RuleOcr, RuleClick],
                check_image: RuleImage,
                buy_click: Union[RuleImage, RuleClick] = None):
        """
        购买一个物品
        :param check_image: 购买确认时候的图片
        :param start_click: 开始点击
        :param buy_click: 购买按钮，缺省用 C_BUY_ONE。不同商品详情弹窗按钮位置不同时由调用方传入，
                          传 RuleImage 则匹配到才点，传 RuleClick 则按坐标点
        :return: True 买到，False 没买（如人民币弹窗/没点成），None 详情打不开（如与店主羁绊不够）
        """
        open_count = 0
        while 1:
            self.screenshot()

            if self.appear(check_image):
                break
            if open_count >= BUY_OPEN_MAX:
                logger.warning(f'Can not open {start_click.name}, skip')
                return None

            if isinstance(start_click, RuleImage):
                if self.appear_then_click(start_click, interval=1):
                    open_count += 1
                    continue
            elif isinstance(start_click, RuleOcr):
                if self.ocr_appear_click(start_click, interval=1):
                    open_count += 1
                    continue
            elif isinstance(start_click, RuleClick):
                if self.click(start_click, interval=1):
                    open_count += 1
                    continue
        # 购买按钮：调用方没传就用默认的 C_BUY_ONE
        if buy_click is None:
            buy_click = self.C_BUY_ONE
        click_count = 0
        timer = Timer(BUY_TIMEOUT)
        timer.start()
        while 1:
            self.screenshot()

            if self.appear(self.I_BUY_RMB):
                # 用人民币购买的，就取消
                logger.warning('OAS do not support buy with RMB')
                while 1:
                    self.screenshot()
                    if not self.appear(self.I_BUY_RMB):
                        break
                    if self.click(self.C_BUY_CANCEL, interval=1):
                        continue
                return False

            if self.appear(self.I_BUY_SUCCESS):
                self.ui_click_until_smt_disappear(random_click(), self.I_BUY_SUCCESS, interval=0.8)
                logger.info('Get reward success')
                break

            if self.ui_reward_appear_click():
                while 1:
                    self.screenshot()
                    # 等待动画结束
                    if not self.appear(self.I_UI_REWARD, threshold=0.6):
                        logger.info('Get reward success')
                        break
                    # 一直点击
                    if self.ui_reward_appear_click():
                        continue
                break

            # 点不到商品就及时退出：连点次数上限 + 整体超时，避免无限循环和 GameTooManyClickError
            if click_count >= BUY_CLICK_MAX or timer.reached():
                logger.warning(f'Buy failed, click_count: {click_count}')
                return False

            if isinstance(buy_click, RuleImage):
                if self.appear_then_click(buy_click, interval=BUY_CLICK_INTERVAL):
                    click_count += 1
                    continue
            elif self.click(buy_click, interval=BUY_CLICK_INTERVAL):
                click_count += 1
                continue

        return True

    def buy_more(self, start_click: Union[RuleImage, RuleOcr, RuleClick],
                 number: int = None,
                 buy_click: Union[RuleImage, RuleClick] = None) -> bool:
        """
        购买多个物品
        :param start_click:
        :param number: 不指定就是拉满
        :param buy_click: 详情弹窗里的购买按钮，缺省用通用的 C_BUY_MORE。
            传 RuleImage 则匹配到才点（按钮位置/主题变化也不会点空），传 RuleClick 则按坐标点
        :return: 是否确认买成
        """
        if buy_click is None:
            buy_click = self.C_BUY_MORE
        try_click_count = 0
        has_number = False
        while 1:
            self.screenshot()

            if self.appear(self.I_BUY_PLUS):
                # 有数量选择条，可以加满
                has_number = True
                break
            # 像「御行碎片礼包」这类只卖一个的，弹窗里没有数量条，直接进入购买
            if isinstance(buy_click, RuleImage) and self.appear(buy_click):
                logger.info('No number bar in this dialog, buy directly')
                break
            if try_click_count >= 5:
                logger.warning(f'Buy_more failed, try_click_count: {try_click_count}')
                logger.warning('Close the purchase')
                self.screenshot()
                return False

            if isinstance(start_click, RuleImage):
                if self.appear_then_click(start_click, interval=1):
                    try_click_count += 1
                    continue
            elif isinstance(start_click, RuleOcr):
                if self.ocr_appear_click(start_click, interval=1):
                    try_click_count += 1
                    continue
            elif isinstance(start_click, RuleClick):
                if self.click(start_click, interval=1):
                    try_click_count += 1
                    continue
        # 设置购买的数量（没有数量条的弹窗跳过这一步）
        if has_number:
            if number is None:
                # 不指定数量就是点「加满」
                self.appear_then_click(self.I_BUY_PLUS, interval=0.4)
                time.sleep(0.5)
                self.appear_then_click(self.I_BUY_PLUS, interval=0.4)
            else:
                # 四次截图数字都一样，就可以退出了
                number_record = []
                ocr_timer = Timer(0.8)
                ocr_timer.start()
                while 1:
                    self.screenshot()

                    if self.appear_then_click(self.I_BUY_ADD, interval=0.8):
                        continue

                    if not ocr_timer.reached():
                        continue
                    ocr_timer.reset()
                    current = self.O_BUY_NUMBER.ocr(self.device.image)
                    if current >= number:
                        break
                    if current == 0:
                        logger.warning(f'OCR current number failed {current}')
                    number_record.append(current)
                    if len(number_record) >= 4:
                        if number_record[0] == number_record[1] == number_record[2] == number_record[3]:
                            break
                        number_record.pop(0)

        buy_more_mx_click = 5
        buy_limit_retry = 0

        # 购买确认
        while 1:
            self.screenshot()

            if self.ui_reward_appear_click():
                time.sleep(0.5)
                while 1:
                    self.screenshot()
                    # 等待动画结束
                    if not self.appear(self.I_UI_REWARD, threshold=0.6):
                        logger.info('Get reward success')
                        break
                    # 一直点击
                    if self.ui_reward_appear_click():
                        continue
                return True

            if buy_more_mx_click <= 0:
                logger.warning('Buy more click times limit')
                return False

            # 如果这个购买已达上限：点掉提示后重试一次（游戏会把数量压到上限内）
            if self.appear(self.I_UI_CONFIRM_SAMLL):
                self.ui_click_until_disappear(self.I_UI_CONFIRM_SAMLL, interval=1)
                logger.warning('Buy number limit')
                buy_limit_retry += 1
                if buy_limit_retry > 2:
                    logger.warning('Buy number limit, give up')
                    return False
                time.sleep(0.5)
                continue

            if isinstance(buy_click, RuleImage):
                if self.appear_then_click(buy_click, interval=2):
                    buy_more_mx_click -= 1
                    continue
            elif self.click(buy_click, interval=2):
                buy_more_mx_click -= 1
                continue

    def buy_check_money(self, target: RuleOcr, minimum: int):
        """
        检查钱是否足够
        :param target:
        :param minimum:
        :return:
        """
        self.screenshot()
        if not isinstance(target, RuleOcr):
            logger.error('Target is not RuleOcr')
            return False
        current = target.ocr(self.device.image)
        if not isinstance(current, int):
            logger.warning('OCR current money failed')
            return False
        if current >= minimum:
            logger.info('Money is enough')
            return True
        logger.info('Money is not enough')
        return False



if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = Buy(c, d)

