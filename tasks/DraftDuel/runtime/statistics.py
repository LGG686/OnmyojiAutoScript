"""匹配等待页胜场读数与大轮流程状态。"""

import re
import time
import unicodedata
import uuid

from module.logger import logger


class DraftDuelStatisticsMixin:
    def _initialize_round_statistics(self):
        self._stats_round_id = uuid.uuid4().hex
        self._stats_round_finalized = False
        self.draft_victory_count = None
        self._victory_observed_after = None
        self._victory_valid_after = None

    @staticmethod
    def _parse_victory_count(text):
        text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text)))
        match = re.fullmatch(r'([0-6零〇一二三四五六Oo])(?:番|场|場)?(?:胜|勝)?', text)
        if not match:
            return None
        value = match[1]
        if value in '零〇Oo':
            return 0
        return int(value) if value.isdigit() else '一二三四五六'.index(value) + 1

    def _observe_victory_count(self):
        """每次战后回到等待页读取一次，连续两帧一致；失败不覆盖旧读数。"""
        finished = getattr(self, 'draft_finished_small_games', 0)
        if getattr(self, '_victory_observed_after', None) == finished:
            return
        candidate, stable = None, 0
        for attempt in range(5):
            if attempt:
                time.sleep(0.15)
                self.screenshot()
            if not self._is_draft_rank_page():
                break
            value = self._parse_victory_count(self.O_VICTORY_COUNT.ocr(self.device.image))
            if value is not None and value == candidate:
                stable += 1
            else:
                candidate, stable = value, 1 if value is not None else 0
            if stable >= 2:
                self.draft_victory_count = value
                self._victory_valid_after = finished
                logger.info(f'DraftDuel victory_count={value}, finished_small_games={finished}')
                self._victory_observed_after = finished
                return
        self._victory_observed_after = finished
        logger.warning('DraftDuel victory_count unreadable; retain last valid value')

    def _record_small_game_stats(self):
        return None

    def _finalize_round_stats(self, *, completed, reason=''):
        self._stats_round_finalized = True