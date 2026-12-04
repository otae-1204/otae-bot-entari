"""B 站卡片本地预览：用仓库里的图片和示例资料出图，不启动 bot、不访问 B 站。

用法：
    .venv/bin/python scripts/preview/preview_bilibili_cards.py
    .venv/bin/python scripts/preview/preview_bilibili_cards.py --only video,live_on
    .venv/bin/python scripts/preview/preview_bilibili_cards.py --write-doc-figure

出图需要 render-server（otae.render.url，默认 http://127.0.0.1:41770，见
docs/operations/render_server.md）。产物在 output/bilibili-cards/：每个用例一张原尺寸 PNG，
外加 board_media / board_dynamic / board_multi_image / board_special / board_edge 五张对照板
（并排后缩到 1 倍）。--write-doc-figure 把 board_media 写入 docs/images/bilibili-cards-sakura.png，
是更新文档配图的唯一方式；--doc-figure 可改写到其他路径。
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import shutil
import sys
import time
import types
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# 只载入渲染与数据模型，不经过插件入口（那里会注册指令与定时任务）。
_package = types.ModuleType("bilibili_card_preview")
_package.__path__ = [str(ROOT / "plugins/bilibilibot")]
sys.modules[_package.__name__] = _package
models = importlib.import_module(f"{_package.__name__}.models")
cards = importlib.import_module(f"{_package.__name__}.rendering.cards")

DOC_FIGURE = ROOT / "docs/images/bilibili-cards-sakura.png"
DOC_COVER = ROOT / "docs/images/bilibili-cards-video-cover.jpg"
DOC_LIVE_COVER = ROOT / "docs/images/bilibili-cards-live-cover.jpg"
BIOMES = ROOT / "assets/image/minecraft_plugin/biomes"

# 固定的北京时间，配图与时区无关。
CST = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 4, 21, 0, tzinfo=CST)
TS = int(datetime(2026, 12, 4, 19, 30, tzinfo=CST).timestamp())
LIVE_START = int(datetime(2026, 12, 4, 20, 2, tzinfo=CST).timestamp())

BOARD_BACKGROUND = (247, 241, 244)


def _bytes(path: Path) -> bytes:
    return path.read_bytes()


def _jpeg(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def _crop(raw: bytes, box: tuple[float, float, float, float]) -> bytes:
    with Image.open(BytesIO(raw)) as source:
        image = source.convert("RGB")
    w, h = image.size
    return _jpeg(image.crop((int(w * box[0]), int(h * box[1]), int(w * box[2]), int(h * box[3]))))


def _marked(size: tuple[int, int]) -> bytes:
    """四角带白色标记的示例图：一眼看出封面有没有被裁掉。"""
    width, height = size
    image = Image.new("RGB", size, (196, 178, 200))
    draw = ImageDraw.Draw(image)
    draw.polygon(((0, height * 0.7), (width * 0.4, height * 0.45), (width, height * 0.75), (width, height), (0, height)), fill=(150, 133, 160))
    mark = max(16, min(width, height) // 8)
    for x, y, dx, dy in ((0, 0, 1, 1), (width - 1, 0, -1, 1), (0, height - 1, 1, -1), (width - 1, height - 1, -1, -1)):
        draw.line(((x, y + dy * mark), (x, y), (x + dx * mark, y)), fill="white", width=max(4, mark // 4))
    return _jpeg(image)


def _url(name: str) -> str:
    return f"https://i0.hdslb.com/bfs/preview/{name}.jpg"


def _cases() -> dict[str, tuple[models.BiliCard, dict[str, bytes]]]:
    video_cover = _bytes(DOC_COVER)
    live_cover = _bytes(DOC_LIVE_COVER)
    biomes = [_bytes(BIOMES / name) for name in ("cherry_morning.jpg", "plains_golden.jpg", "aurora_night.jpg", "lush_night.jpg")]
    pool = [*biomes, video_cover, live_cover]
    pool += [
        _crop(biomes[0], (0.25, 0.0, 0.95, 0.85)),
        _crop(biomes[2], (0.05, 0.1, 0.75, 0.95)),
        _crop(biomes[3], (0.2, 0.05, 0.9, 0.9)),
    ]
    gallery = {_url(f"g{index}"): raw for index, raw in enumerate(pool)}
    gallery_urls = list(gallery)

    base = dict(author="花园电台", uid="123456789", published_at=TS)
    video = models.BiliCard(
        "video",
        "晚风电台｜一起听歌，聊聊今天的小事",
        description="把忙碌留在白天，把音乐留给今晚。一起度过轻松的晚间时光。",
        cover_url=_url("video"),
        url="https://www.bilibili.com/video/BV1xx411c7mD",
        item_id="BV1xx411c7mD",
        **base,
    )
    live = dict(
        title="晚风电台｜一起听歌，聊聊今天的小事",
        cover_url=_url("live"),
        url="https://live.bilibili.com/123456",
        room_id="123456",
        author="花园电台",
        uid="123456789",
    )

    def dynamic(title: str, description: str, item_id: str, **extra) -> models.BiliCard:
        extra.setdefault("url", f"https://t.bilibili.com/{item_id}")
        return models.BiliCard("dynamic", title, description=description, item_id=item_id, **base, **extra)

    schedule = (
        "【本周直播安排更新】大家久等啦！这周稍微调整了一下开播节奏：\n\n"
        "・周四 20:00  #明日方舟终末地# 1.7「暴君武装」高难初见开荒\n"
        "・周六 21:00  晚风歌回 + 读棉花糖\n"
        "・周日 休息一天，剪下期攻略视频\n\n"
        "感谢 @电台房管 帮忙整理了上期的歌单，想听什么曲子可以直接在评论区点歌！#晚风电台# #日常#"
    )
    long_text = "\n".join(
        f"第 {index} 段：这是一段很长的动态正文，用来检查超长文字的截断、换行和段落间距是否稳定。#长文测试# @电台房管"
        for index in range(1, 30)
    )

    def gallery_card(count: int, total: int | None = None, item_id: str = "987654321100002222") -> models.BiliCard:
        urls = gallery_urls[:count]
        return dynamic(
            f"这次线下展拍了一堆返图！{count} 张先放这里",
            f"这次线下展拍了一堆返图！{count} 张先放这里～ #明日方舟终末地# #漫展返图#",
            item_id,
            url=f"https://www.bilibili.com/opus/{item_id}",
            image_urls=urls,
            image_count=total or count,
            cover_url=urls[0],
        )

    covers = {_url("video"): video_cover, _url("live"): live_cover}
    result: dict[str, tuple[models.BiliCard, dict[str, bytes]]] = {
        # board_media
        "video": (video, covers),
        "live_on": (models.BiliCard("live_on", live_started_at=LIVE_START, **live), covers),
        "live_off": (models.BiliCard("live_off", live_duration_seconds=2 * 3600 + 18 * 60, **live), covers),
        # board_dynamic
        "dynamic_text": (dynamic(schedule.splitlines()[0][:40], schedule, "987654321012345678"), {}),
        "dynamic_forward": (
            dynamic(
                "今晚八点准时冲这个！终于等到聂菲斯开放了",
                "今晚八点准时冲这个！终于等到聂菲斯开放了",
                "987654321099887766",
                forward=models.BiliForward(
                    author="明日方舟终末地",
                    kind="原动态",
                    text="#明日方舟终末地# 「暴君武装」第二阶段现已开启！\n"
                    "全新阶梯关卡 Ⅰ–Ⅷ 同步开放，完成关键档位挑战即可领取蚀刻章与养成补给。\n"
                    "活动时间：12月4日 12:00 — 12月18日 03:59",
                ),
            ),
            {},
        ),
        "dynamic_opus": (
            dynamic(
                "提弗洛斯全方位首发攻略｜技能拆解与配队一图流",
                "整理了三天终于肝完啦！本期把技能循环、武器词条和实战轴都放进图里了。\n"
                "有任何数值勘误欢迎在评论区指出～ #明日方舟终末地# #攻略#",
                "987654321055443322",
                url="https://www.bilibili.com/opus/987654321055443322",
                cover_url=_url("video"),
                image_urls=[_url("video")],
                image_count=1,
            ),
            covers,
        ),
        # board_multi_image
        "images_4": (gallery_card(4, item_id="987654321100001111"), gallery),
        "images_12": (gallery_card(9, total=12), gallery),
        # board_special
        "forward_video": (
            dynamic(
                "这波前瞻内容量拉满！今晚八点一起边看边聊",
                "这波前瞻内容量拉满！今晚八点一起边看边聊，别忘点个预约～ #明日方舟终末地#",
                "987654321100003333",
                forward=models.BiliForward(
                    author="明日方舟终末地",
                    kind="投稿视频",
                    title="《明日方舟：终末地》1.7 版本「暴君武装」PV 正式公开",
                    text="全新高难阶梯挑战「暴君武装」与新干员实机演示公开，更多版本情报将在前瞻节目揭晓。",
                    cover_url=_url("video"),
                ),
            ),
            covers,
        ),
        "reserve": (
            dynamic(
                "【周六歌回曲单征集】先定一下本周六的专场主题，大家投个票～",
                "【周六歌回曲单征集】先定一下本周六的专场主题，大家投个票～\n"
                "明晚的 1.7 版本特别前瞻也会同步开播陪看，记得先点预约不错过！ #晚风电台#",
                "987654321100004444",
                attachment=models.BiliAttachment(
                    "reserve",
                    tag="直播预约",
                    title="1.7 版本「暴君武装」前瞻陪看专场",
                    meta="预计 12-06 19:30 直播  ·  18,420 人预约",
                ),
            ),
            {},
        ),
        "vote": (
            dynamic(
                "周六晚风歌回想先听哪个专场？",
                "周六晚风歌回想先听哪个专场？投票截止到周五晚 10 点，票数最高的直接排进开场曲单！ #歌回#",
                "987654321100005555",
                attachment=models.BiliAttachment(
                    "vote",
                    tag="动态投票",
                    title="周六歌回开场专场选择",
                    meta="3,420 人参与  ·  截止 12-05 22:00",
                    options=["二次元经典燃曲串烧", "深夜治愈系抒情翻唱", "游戏 OST / 终末地印象曲", "随机点歌自由发挥"],
                ),
            ),
            {},
        ),
        # board_edge
        "failed_cover": (replace_card(video, cover_url=_url("missing")), {}),
        "images_1": (gallery_card(1), gallery),
        "images_2": (gallery_card(2), gallery),
        "images_3": (gallery_card(3), gallery),
        "images_9": (gallery_card(9), gallery),
        "images_12_partial": (gallery_card(9, total=12), {k: v for k, v in gallery.items() if not k.endswith(("g2.jpg", "g8.jpg"))}),
        "long_text": (dynamic(long_text.splitlines()[0][:40], long_text, "987654321100006666"), {}),
        "forward_deleted": (
            dynamic("可惜原动态没了", "可惜原动态没了", "987654321100007777", forward=models.BiliForward(deleted=True)),
            {},
        ),
        "forward_legacy": (
            dynamic(
                "今晚八点准时冲这个！",
                "今晚八点准时冲这个！\n\n// 转发：#明日方舟终末地# 「暴君武装」第二阶段现已开启！",
                "987654321100008888",
            ),
            {},
        ),
        "common_goods": (
            dynamic(
                "新周边到货啦",
                "新周边到货啦，链接放下面了～",
                "987654321100009999",
                attachment=models.BiliAttachment("goods", tag="UP主的推荐", title="晚风电台 亚克力立牌", meta="¥39.9  ·  共 3 件商品"),
            ),
            {},
        ),
        "live_idle": (models.BiliCard("live_idle", **live), covers),
        "live_off_unknown": (models.BiliCard("live_off", live_duration_seconds=None, **live), covers),
        "portrait_cover": (replace_card(video, cover_url=_url("portrait")), {_url("portrait"): _marked((540, 960))}),
        "ultrawide_cover": (replace_card(video, cover_url=_url("wide")), {_url("wide"): _marked((1600, 400))}),
        "long_title": (
            replace_card(
                video,
                title="这是一个很长的标题，用于检查封面、标题、简介和底部链接是否挤在一起。" * 4,
                author="名字很长的花园电台主播" * 6,
                description="简介也很长，需要自动换行和截断。" * 30,
            ),
            covers,
        ),
    }
    return result


def replace_card(card: models.BiliCard, **changes) -> models.BiliCard:
    from dataclasses import replace

    return replace(card, **changes)


BOARDS = {
    "board_media": ["video", "live_on", "live_off"],
    "board_dynamic": ["dynamic_text", "dynamic_forward", "dynamic_opus"],
    "board_multi_image": ["images_4", "images_12"],
    "board_special": ["forward_video", "reserve", "vote"],
    "board_edge_media": ["failed_cover", "portrait_cover", "ultrawide_cover", "long_title"],
    "board_edge_live": ["live_idle", "live_off_unknown"],
    "board_edge_images": ["images_1", "images_2", "images_3", "images_9", "images_12_partial"],
    "board_edge_text": ["long_text", "forward_deleted", "forward_legacy", "common_goods"],
}


def board(paths: list[Path], destination: Path) -> None:
    """并排拼板后缩到 50%（逻辑 1 倍），方便在聊天里查看。"""
    images = [Image.open(path).convert("RGB") for path in paths]
    gap = pad = 36
    width = sum(image.width for image in images) + gap * (len(images) - 1) + pad * 2
    height = max(image.height for image in images) + pad * 2
    canvas = Image.new("RGB", (width, height), BOARD_BACKGROUND)
    x = pad
    for image in images:
        canvas.paste(image, (x, pad))
        x += image.width + gap
    canvas.resize((width // 2, height // 2), Image.Resampling.LANCZOS).save(destination, format="PNG")


async def render_all(names: list[str], output: Path) -> dict[str, Path]:
    cases = _cases()
    written: dict[str, Path] = {}
    for name in names:
        card, images = cases[name]
        png = await cards.render_bili_card(card, images, now=NOW)
        path = output / f"{name}.png"
        path.write_bytes(png)
        written[name] = path
        with Image.open(BytesIO(png)) as image:
            print(f"{name}: {image.width}x{image.height}")
    return written


def _use_production_timezone() -> None:
    """卡片按本机时区显示时间；预览固定用线上主机的北京时间，配图与开发机时区无关。"""
    os.environ["TZ"] = "CST-8"  # POSIX 写法，glibc 与 Windows CRT 都认
    if hasattr(time, "tzset"):
        time.tzset()


def main() -> None:
    _use_production_timezone()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=ROOT / "output/bilibili-cards")
    parser.add_argument("--only", help="逗号分隔的用例名；省略时渲染全部并拼板")
    parser.add_argument("--write-doc-figure", action="store_true", help="同时更新文档配图（board_media）")
    parser.add_argument("--doc-figure", type=Path, default=DOC_FIGURE, help="--write-doc-figure 的目标路径")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    every = list(_cases())
    names = [name.strip() for name in args.only.split(",")] if args.only else every
    if args.write_doc_figure:
        names = list(dict.fromkeys([*names, *BOARDS["board_media"]]))
    unknown = sorted(set(names) - set(every))
    if unknown:
        parser.error(f"unknown case(s): {', '.join(unknown)}; known: {', '.join(every)}")
    written = asyncio.run(render_all(names, args.output))
    for board_name, members in BOARDS.items():
        if all(member in written for member in members):
            board([written[member] for member in members], args.output / f"{board_name}.png")
    if args.write_doc_figure:
        args.doc_figure.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.output / "board_media.png", args.doc_figure)
        print(f"updated {args.doc_figure}")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
