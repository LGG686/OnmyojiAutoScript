# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re
import time

from module.logger import logger
from module.atom.image import RuleImage
from tasks.GameUi.default_pages import page_shirin

from tasks.GameUi.page import page_main, page_guild
from tasks.GameUi.game_ui import GameUi
from tasks.Component.Buy.buy import Buy
from tasks.WeeklyPurchase.assets import WeeklyPurchaseAssets
from tasks.WeeklyPurchase.config import GuildStore
from tasks.WeeklyPurchase.page import page_guild_store


# 翻页沿用原来的 S_GUILD_STORE（RuleSwipe）：从 (806,460) 区域滑到 (754,360) 区域，
# 一次走一行。进店默认就在列表顶部，不需要先往上滑。


def parse_remain(text: str):
    """从「本周剩余数量N」里取 N，取不到返回 None；显示「已购买」返回 0"""
    if '已购买' in text:
        return 0
    # 小字号 OCR 常把「余」认成「全/佘」、「剩」认成「剌/剩」，先归一再匹配
    text = text.replace('全', '余').replace('佘', '余').replace('剌', '剩')
    matched = re.findall(r'本周剩余数量(\d{1,2})(?!\d)', text)
    if not matched:
        return None
    try:
        return int(matched[0])
    except ValueError:
        return None


class Guild(Buy, GameUi, WeeklyPurchaseAssets):

    def _default_detect_categories(self) -> set[str]:
        categories = super()._default_detect_categories()
        categories.add("guild")
        return categories

    def execute_guild(self, con: GuildStore = None, navigate: bool = True, dry_run: bool = False):
        if not con.enable:
            logger.warning('Guild store is disabled in config')
            return
        logger.hr('Start guild', 1)
        if navigate:
            self._weekly_purchase_guild_navigation = True
            self._weekly_purchase_shrine_random_clicked = False
            try:
                self.goto_page(page_guild_store)
            finally:
                self._weekly_purchase_guild_navigation = False
            logger.info('Enter guild store success')
            time.sleep(0.5)

        self._guild_shopping(con, dry_run=dry_run)

        # 回去
        if navigate:
            self.goto_page(page_shirin)

    def _guild_shopping(self, con: GuildStore, dry_run: bool = False):
        """商店当前页开始：逐项识别购买 + 翻页，直到买齐或到底"""
        items = self._guild_items(con)
        # 状态：None 还没见到 / 'bought' 本次买成 / 'sold_out' 本周已买满 / 'failed' 见到了但没买成
        state = {name: None for name, _, _ in items}
        swipe_cnt, max_swipe = 0, 6
        while swipe_cnt <= max_swipe:
            self.screenshot()
            # 同一屏里的商品一次扫完（买成一屏后会重新截图，位置变了也认得到）
            self._guild_scan(items, state, dry_run=dry_run)
            if all(state[name] in ('bought', 'sold_out', 'dry') for name, _, _ in items):
                break
            # 皮肤券固定在最后一页最后一行，它出现就说明已经到底，不用再滑
            if self.appear(self.I_GUILD_SKIN, interval=1):
                logger.info('Guild store reaches bottom (skin ticket in sight)')
                # 到底这一屏的商品可能压在底边读不到数量，最后再扫一遍（允许贴底直接买），
                # 宁可多点一次也不能漏买
                self._guild_scan(items, state, dry_run=dry_run, force=True)
                break
            if swipe_cnt >= max_swipe:
                break
            # 沿用原来的滑动资产：一次走一行
            self.swipe(self.S_GUILD_STORE, interval=1.5)
            time.sleep(1.5)
            swipe_cnt += 1
            logger.attr('swipe', swipe_cnt)

        bought = [name for name, s in state.items() if s == 'bought']
        sold = [name for name, s in state.items() if s == 'sold_out']
        dry = [name for name, s in state.items() if s == 'dry']
        unseen = [name for name, s in state.items() if s is None]
        failed = [name for name, s in state.items() if s == 'failed']
        logger.info(f'Guild store bought: {bought}')
        logger.info(f'Guild store already bought out: {sold}')
        if dry:
            logger.info(f'Guild store would buy (dry run): {dry}')
        if unseen:
            logger.info(f'Guild store not in sight (already bought before?): {unseen}')
        if failed:
            logger.warning(f'Guild store buy failed: {failed}')
        elif not unseen:
            logger.info('Guild store all configured items done')

    def _guild_items(self, con: GuildStore) -> list[tuple[str, RuleImage, int]]:
        """
        配置项 -> (名字, 卡片模板, 至少需要多少功勋)
        门槛按「大致花费」估算，真正的上限由 buy_more 的加满兜底
        """
        candidates = (
            ('honor_gift', self.I_GUILD_HONOR_GIFT, 210, con.honor_gift),
            ('mystery_amulet', self.I_GUILD_BLUE, 240, con.mystery_amulet),
            ('black_daruma_scrap', self.I_GUILD_SCRAP, 200, con.black_daruma_scrap),
            ('skin_ticket', self.I_GUILD_SKIN, 50, con.skin_ticket),
            ('bell', self.I_GUILD_BELL, 80, con.bell),
            ('exp_scroll', self.I_GUILD_EXP_SCROLL, 180, con.exp_scroll),
            ('daruma', self.I_GUILD_DARUMA, 110, con.daruma),
            ('soul', self.I_GUILD_SOUL, 400, con.soul),
        )
        return [(name, asset, money) for name, asset, money, enabled in candidates if enabled]

    def _guild_scan(self, items, state: dict, dry_run: bool = False, force: bool = False) -> bool:
        """
        在当前画面里逐项检查并购买，返回本轮是否买到过东西
        调用前必须已经 screenshot，appear 自己不会截图
        """
        bought_any = False
        for name, asset, money_min in items:
            if state[name] is not None:
                continue
            if not self.appear(asset, interval=1.5):
                continue
            result = self._guild_buy(name, asset, money_min, dry_run=dry_run, force=force)
            if result in ('sold_out', 'bought', 'dry'):
                # 本周已买满就不用再点它，也不要报漏买；dry 同一件只报一次
                state[name] = result
            elif result == 'failed':
                state[name] = 'failed'
            if result == 'bought':
                bought_any = True
                time.sleep(0.5)
                self.screenshot()
        return bought_any

    def _guild_buy(self, name: str, asset: RuleImage, money_min: int,
                   dry_run: bool = False, force: bool = False) -> str:
        """
        购买单个商品
        :return: 'bought' 买成 / 'sold_out' 本周已买满 / 'failed' 没买成（下轮再试）
        """
        logger.hr(f'Guild {name}', 2)
        self.screenshot()
        if not self.buy_check_money(self.O_GUILD_TOTAL, money_min):
            logger.warning(f'Guild {name}: not enough money')
            return 'failed'
        remain = self.check_remain(asset)
        card = tuple(asset.roi_front)
        if remain == 0:
            logger.info(f'Guild {name}: sold out (remain 0) at {card}')
            return 'sold_out'
        if remain < 0:
            # 卡片压在列表底边时红条被面板挡住，读不到数量就点开买不可靠（已售罄的会白点一轮）
            # 这种情况先跳过，滑一屏再识别
            r = self.O_GUILD_REMAIN.roi
            if r[1] + r[3] > 600 and not force:
                logger.info(f'Guild {name}: card at bottom edge, remain unreadable, retry after swipe')
                return 'retry'
            logger.warning(f'Guild {name}: remain unknown, try to buy anyway')
        if dry_run:
            logger.info(f'Guild {name}: DRY RUN, card at {card}, remain {remain}, would buy')
            return 'dry'
        # 御行碎片礼包本来就是单个出售，走 buy_one；其余走 buy_more（能买几个买几个）
        if name == 'black_daruma_scrap':
            ok = self.buy_one(asset, self.I_GUILD_CHECK_SCRAP, buy_click=self.I_GUILD_BUY)
        else:
            ok = self.buy_more(asset, buy_click=self.I_GUILD_BUY)
        if ok:
            logger.info(f'Guild {name}: buy success (remain before {remain})')
            # 单笔购买有上限（实测风铃一次最多 10 个），剩余还有就再买一轮
            for _ in range(2):
                time.sleep(1)
                self.screenshot()
                if not self.appear(asset, interval=1):
                    break
                if self.check_remain(asset) <= 0:
                    break
                logger.info(f'Guild {name}: still in stock, buy again')
                if not self.buy_more(asset, buy_click=self.I_GUILD_BUY):
                    break
            return 'bought'
        logger.warning(f'Guild {name}: buy failed (remain before {remain})')
        return 'failed'

    def check_remain(self, image: RuleImage, retry: int = 3) -> int:
        """
        读取卡片上的「本周剩余数量N」
        :return: 剩余数量；解析失败返回 -1（不能当 0，否则会静默跳过一整件商品）
        """
        for i in range(retry):
            self.screenshot()
            # 「本周剩余数量N」红条在图标下方约 83px，整行高 33；横向多留一点，避免数字被判掉
            self.O_GUILD_REMAIN.roi[0] = image.roi_front[0] - 48
            self.O_GUILD_REMAIN.roi[1] = image.roi_front[1] + 83
            self.O_GUILD_REMAIN.roi[2] = 174
            self.O_GUILD_REMAIN.roi[3] = 33
            result = self.O_GUILD_REMAIN.ocr(self.device.image)
            remain = parse_remain(str(result).replace('？', '2').replace('?', '2').replace(':', '；'))
            if remain is not None:
                logger.info(f'Remain: {remain}')
                return remain
            logger.warning(f'Remain parse failed ({i + 1}/{retry}): {result!r} roi {self.O_GUILD_REMAIN.roi}')
            time.sleep(0.5)
        return -1


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('a日常')
    d = Device(c)
    t = Guild(c, d)

    t.execute_guild(c.weekly_purchase.guild_store)
