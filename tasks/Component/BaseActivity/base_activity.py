# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re
from abc import abstractmethod

from module.base.timer import Timer
from module.logger import logger
from module.ocr.sub_ocr import correct_digit_text
from module.ocr.base_ocr import OcrMode
from tasks.Component.GeneralBattle.general_battle import GeneralBattle


def _remaining_tickets(text: str, counter: bool) -> int | None:
    # 纯文字、空结果和被裁掉首位的 00 都不能用来确认零票。
    if not any(char.isdecimal() for char in text):
        return None
    text = correct_digit_text(text.strip())
    if re.fullmatch(r'\d{1,3}(?:[,，]\d{3})+', text):
        text = text.replace(',', '').replace('，', '')
    if text.isdecimal():
        value = int(text)
        return value if value or text == '0' else None
    if counter:
        match = re.fullmatch(r'(\d+)/(\d+)', text)
        if match:
            used, total = map(int, match.groups())
            if total > 0 and used <= total:
                return total - used
    return None


class BaseActivity(GeneralBattle):
    def _challenge_ready(self, missing: Timer) -> bool:
        """只累计连续看不到挑战按钮的时间，战斗本身不计入超时。"""
        if self.ocr_appear(self.O_FIRE):
            missing.clear()
            return True
        if missing.start().reached():
            self.defer_ticket_check('Challenge button not found')
        return False

    def _check_tickets(self, rule, *, wait_for_fire=True) -> bool:
        """连续两帧确认零余额才判定票已用完，无法确认则停止操作并稍后重试。"""
        zero_seen = False
        for _ in range(3):
            if wait_for_fire:
                if not self.wait_until_appear(self.O_FIRE, wait_time=3):
                    zero_seen = False
                    continue
            else:
                self.screenshot()

            text = rule.ocr_single_line(self.device.image, raw=True)
            remaining = _remaining_tickets(text, rule.mode == OcrMode.DIGITCOUNTER)
            if remaining is None:
                logger.warning(f'[{rule.name}] Unclear ticket count at {rule.roi}: {text!r}')
                zero_seen = False
                continue
            if remaining > 0:
                return True
            if zero_seen:
                logger.info(f'[{rule.name}] No tickets left')
                return False
            zero_seen = True

        self.defer_ticket_check(f'[{rule.name}] Unable to confirm ticket count')

    @abstractmethod
    def run(self) -> None:
        pass

    @abstractmethod
    def home_main(self) -> bool:
        """
        从庭院到活动的爬塔界面
        :return:
        """
        pass

    @abstractmethod
    def main_home(self) -> bool:
        """
        从活动的爬塔界面到庭院
        :return:
        """