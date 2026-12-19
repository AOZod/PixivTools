"""Tag 分类与中文词典：原作品、角色、R18、其他。

说明：内置词典覆盖热门原作品、角色、R18 与常用 Tag；未收录的冷门 Tag
保留原文显示，避免依赖联网翻译。
"""

from __future__ import annotations

import csv
import json
import os
import re
from collections import defaultdict
from pathlib import Path

# ---------------------------------------------------------------- 原作品

SOURCE_GROUPS: dict[str, list[str]] = {
    "明日方舟": [
        "明日方舟", "アークナイツ", "Arknights", "arknights",
        "Arknigths", "arkingths", "ア一クナイッ",
    ],
    "明日方舟：终末地": [
        "明日方舟终末地", "明日方舟:终末地", "アークナイツ:エンドフィールド",
        "アークナイツエンドフィールド", "ArknightsEndfield", "Arknights:Endfield",
        "エンドフィールド", "终末地", "endfield", "Endfield",
        "アークナイツェンドフィールド",
    ],
    "蔚蓝档案": [
        "ブルーアーカイブ", "BlueArchive", "Blue Archive", "ブルアカ",
        "碧蓝档案", "蔚蓝档案",
    ],
    "原神": ["原神", "GenshinImpact", "Genshin Impact", "Genshin"],
    "崩坏：星穹铁道": [
        "崩坏星穹铁道", "崩壊スターレイル", "崩壊:スターレイル",
        "HonkaiStarRail", "Honkai: Star Rail", "星穹铁道", "崩铁",
        "スターレイル", "星穹鉄道",
    ],
    "鸣潮": ["鸣潮", "鳴潮", "WutheringWaves", "Wuthering Waves"],
    "绝区零": [
        "绝区零", "ゼンレスゾーンゼロ", "ZenlessZoneZero", "Zenless Zone Zero",
        "ゼンゼロ", "ZZZ",
    ],
    "碧蓝航线": ["碧蓝航线", "アズールレーン", "AzurLane", "Azur Lane", "アズレン"],
    "少女前线": [
        "少女前线", "少女前線", "ドールズフロントライン",
        "GirlsFrontline", "Girls' Frontline",
        "ニューラルクラウド", "NeuralCloud", "云图计划",
    ],
    "Fate/Grand Order": ["Fate/GrandOrder", "Fate/Grand Order", "FGO"],
    "BanG Dream!": [
        "BanG Dream!", "BanGDream!", "BanG_Dream!", "MyGO!!!!!", "MyGO",
        "Ave_Mujica", "Ave Mujica", "バンドリ", "バンドリ！",
    ],
    "学园偶像大师": ["学园偶像大师", "学園アイドルマスター", "学マス"],
    "赛马娘": ["赛马娘", "ウマ娘", "UmaMusume", "Uma Musume"],
    "胜利女神：妮姬": [
        "胜利女神：妮姬", "勝利女神：妮姬", "NIKKE", "Nikke",
        "勝利の女神:NIKKE", "勝利の女神NIKKE", "胜利女神:妮姬",
    ],
    "崩坏3": [
        "崩坏3", "崩壊3rd", "HonkaiImpact3rd", "Honkai Impact 3rd",
        "崩坏三", "崩壊3", "honkai impact",
    ],
    "战双帕弥什": [
        "战双帕弥什", "パニシング:グレイレイヴン", "PunishingGrayRaven",
        "パニグレ",
    ],
    "重返未来：1999": [
        "重返未来1999", "重返未来：1999", "Reverse:1999", "Reverse1999",
        "リバース:1999",
    ],
    "英雄联盟": ["英雄联盟", "LeagueofLegends", "League of Legends", "LOL"],
    "守望先锋": ["守望先锋", "Overwatch"],
    "艾尔登法环": [
        "艾尔登法环", "EldenRing", "Elden Ring", "エルデンリング",
        "ELDENRING:NIGHTREIGN", "Nightreign",
    ],
    "宝可梦": [
        "宝可梦", "ポケモン", "Pokemon", "Pokémon",
        "宝可梦动画", "PokemonAnime",
    ],
    "东方Project": ["东方Project", "東方Project", "東方", "Touhou"],
    "舰队Collection": [
        "舰队Collection", "艦これ", "KantaiCollection", "KanColle",
        "艦隊これくしょん",
    ],
    "偶像大师": ["偶像大师", "アイドルマスター", "Idolmaster", "アイドルマスターシャイニーカラーズ", "シャニマス"],
    "LoveLive!": ["LoveLive!", "ラブライブ!", "ラブライブ"],
    "孤独摇滚!": ["孤独摇滚", "ぼっち・ざ・ろっく!", "Bocchi the Rock!"],
    "碧蓝幻想": [
        "碧蓝幻想", "グランブルーファンタジー", "GranblueFantasy",
        "Granblue Fantasy", "GBF", "グラブル",
    ],
    "Re:从零开始的异世界生活": [
        "Re:从零开始的异世界生活", "Re:ゼロから始める異世界生活", "Re:ゼロ",
        "リゼロ", "Re:Zero", "ReZero",
    ],
    "我推的孩子": ["我推的孩子", "推しの子", "Oshi no Ko", "OshiNoKo"],
    "游戏王": ["游戏王", "遊戯王OCG", "遊戯王", "Yu-Gi-Oh!", "YuGiOh"],
    "无职转生": ["无职转生", "無職転生", "MushokuTensei"],
    "不时轻声地以俄语遮羞的邻座艾莉同学": [
        "不时轻声地以俄语遮羞的邻座艾莉同学",
        "時々ボソッとロシア語でデレる隣のアーリャさん",
        "ロシデレ", "Roshidere",
    ],
    "关于邻家的天使大人": [
        "关于邻家的天使大人",
        "お隣の天使様にいつの間にか駄目人間にされていた件",
        "お隣の天使様",
    ],
    "VOCALOID": ["VOCALOID", "ボーカロイド", "初音ミク", "HatsuneMiku", "Hatsune Miku"],
    "公主连结 Re:Dive": [
        "プリコネ", "プリンセスコネクト", "PrincessConnect", "公主连结",
        "公主链接",
    ],
    "葬送的芙莉莲": ["葬送のフリーレン", "葬送的芙莉莲", "Frieren"],
    "Stella Sora": ["ステラソラ", "StellaSora", "Stella Sora"],
    "Fate系列": [
        "Fate", "Fate/staynight", "Fate/stay night", "Fate/Apocrypha",
        "Fate系列",
    ],
    "魔法少女伊莉雅": [
        "プリズマ☆イリヤ", "PrismaIllya", "Fate/kaleidliner", "魔法少女伊莉雅",
    ],
    "为美好的世界献上祝福": [
        "このすば", "KonoSuba", "この素晴らしい世界に祝福を", "为美好的世界献上祝福",
    ],
    "地下城与勇士": ["アラド戦記", "AradSenki", "地下城与勇士"],
    "千恋＊万花": ["千恋*万花", "千恋万花", "SenrenBanka"],
    "OVERLORD": ["オーバーロード", "OVERLORD"],
    "电锯人": ["チェンソーマン", "ChainsawMan", "电锯人"],
    "刀剑神域": ["SAO", "SwordArtOnline", "ソードアート・オンライン", "刀剑神域"],
    "小林家的龙女仆": [
        "小林さんちのメイドラゴン", "MissKobayashi", "小林家的龙女仆",
    ],
    "白圣女与黑牧师": ["白聖女と黒牧師", "白圣女与黑牧师"],
    "擅长逃跑的殿下": ["逃げ上手の若君", "NigeJouzu", "擅长逃跑的殿下"],
    "Arcaea": ["Arcaea", "arcaea"],
    "Dr.STONE": ["Dr.STONE", "DrStone", "ドクターストーン"],
    "杀戮尖塔": ["SlaytheSpire", "Slay the Spire", "杀戮尖塔"],
    "卡拉彼丘": ["Strinova", "卡拉彼丘"],
    "maimai": ["maimai"],
    "兽娘动物园": ["けものフレンズ", "KemonoFriends", "兽娘动物园"],
    "赛博朋克：边缘行者": ["エッジランナーズ", "Edgerunners", "边缘行者"],
    "异度神剑2": ["ゼノブレイド2", "Xenoblade2", "异度神剑2"],
    "棕色尘埃": ["ブラウンダスト", "BrownDust", "棕色尘埃"],
    "女神异闻录3": ["ペルソナ3", "Persona3", "女神异闻录3"],
    "ATRI": ["ATRI"],
    "少女与战车": ["GuP", "GirlsUndPanzer", "少女与战车"],
    "Helltaker": ["Helltaker"],
    "MiSide": ["MiSide"],
    "NEEDY GIRL OVERDOSE": [
        "NEEDY GIRL OVERDOSE", "NeedyGirlOverdose", "NEEDY_GIRL_OVERDOSE",
    ],
    "海贼王": ["ONEPIECE", "ONE PIECE", "ワンピース", "海贼王"],
    "无畏契约": ["Valorant", "VALORANT", "无畏契约"],
    "少女乐队哭泣": ["ガールズバンドクライ", "GirlsBandCry", "少女乐队哭泣"],
    "罪恶装备": ["ギルティギア", "GuiltyGear", "罪恶装备"],
    "国家队": ["ダリフラ", "DarlingInTheFranxx"],
    "胆大党": ["ダンダダン", "Dandadan"],
    "少女前线2": ["ドールズフロントライン2", "GirlsFrontline2", "少女前线2"],
    "海王星": ["ネプテューヌ", "Neptunia"],
    "塞尔达传说：旷野之息": [
        "ブレスオブザワイルド", "BreathOfTheWild", "旷野之息",
    ],
    "怪物弹珠": ["モンスト", "MonsterStrike", "怪物弹珠"],
    "莉可丽丝": ["リコリス・リコイル", "LycorisRecoil", "莉可丽丝"],
    "七大罪": ["七つの大罪", "SevenDeadlySins", "七大罪"],
    "我的英雄学院": [
        "僕のヒーローアカデミア", "MyHeroAcademia", "我的英雄学院",
    ],
    "咒术回战": ["呪術廻戦", "JujutsuKaisen", "咒术回战"],
    "甲铁城的卡巴内瑞": ["甲鉄城のカバネリ", "Kabaneri", "甲铁城的卡巴内瑞"],
    "白夜极光": ["白夜極光", "AlchemyStars", "白夜极光"],
    "花骑士": ["花騎士", "FlowerKnightGirl"],
    "超辉夜姬": ["超かぐや姫!"],
    "异环": ["NTE", "异环", "NevernessToEverness"],
    "边狱公司": ["LCB", "LimbusCompany", "边狱公司"],
    "SiNiSistar": ["SiNiSistar"],
    "巴哈姆特之怒": ["shingeki no bahamut", "巴哈姆特之怒"],
    "魔女之旅": ["majo no tabitabi", "魔女之旅"],
    "星引擎": ["アストラルパーティー", "AstralParty"],
}

# ---------------------------------------------------------------- 角色

CHARACTER_GROUPS: dict[str, dict[str, list[str]]] = {
    "明日方舟": {
        "阿米娅": ["アーミヤ", "阿米娅"],
        "菈玛莲": ["ラケラマリン", "Laqeramaline", "菈玛莲"],
        "莫斯提马": ["モスティマ", "Mostima", "莫斯提马"],
        "德克萨斯": ["テキサス", "Texas", "德克萨斯"],
        "凯尔希": ["ケルシー", "Kal'tsit", "凯尔希"],
        "迷迭香": ["ロスモンティス", "Rosmontis", "迷迭香"],
        "提丰": ["ティフォン", "Typhon", "提丰"],
        "夕": ["シー", "夕"],
        "铃兰": ["スズラン", "Suzuran", "铃兰"],
        "斯卡蒂": ["スカジ", "Skadi", "斯卡蒂"],
        "普瑞赛斯": ["プリースティス", "Priestess", "普瑞赛斯"],
        "特蕾西娅": ["テレジア", "Theresa", "特蕾西娅"],
        "拉普兰德": ["ラップランド", "Lappland", "拉普兰德"],
        "温蒂": ["ウィーディ", "Weedy", "温蒂"],
        "能天使": ["エクシア", "Exusiai", "能天使"],
        "薄绿": ["ミント", "Mint", "薄绿"],
        "黍": ["シュウ", "Shu", "黍"],
        "蕾缪安": ["レミュアン", "Lemuen", "蕾缪安"],
        "艾雅法拉": ["エイヤフィヤトラ", "Eyjafjalla", "艾雅法拉"],
        "羽毛笔": ["ラ・プルマ", "La Pluma", "羽毛笔"],
        "煌": ["ブレイズ", "Blaze", "煌"],
        "博士": ["ドクター", "Doctor", "博士"],
        "缪尔赛思": ["ミュルジス", "Muelsyse", "缪尔赛思"],
        "爱布拉娜": ["エブラナ", "Eblana", "爱布拉娜"],
        "空弦": ["アルケット", "Archetto", "空弦"],
        "薇薇安娜": ["ウルピスフォリア", "Vulpisfolia", "薇薇安娜"],
        "水月": ["ミヅキ", "Mizuki", "水月"],
        "塑心": ["ヴィルトゥオーサ", "Virtuosa", "塑心"],
        "史尔特尔": ["スルト", "Surtr", "史尔特尔"],
        "陈": ["チェン", "Ch'en", "陈"],
        "莱伊": ["レイ", "Ray", "莱伊"],
        "塔露拉": ["タルラ", "Talulah", "塔露拉"],
        "白金": ["プラチナ", "Platinum", "白金"],
        "泥岩": ["マドロック", "Mudrock", "泥岩"],
        "伊内丝": ["イネス", "Ines", "伊内丝"],
        "妮芙": ["ニンフ", "Nymph", "妮芙"],
        "初雪": ["プラマニクス", "Pramanix", "初雪"],
        "霍尔海雅": ["ホルハイヤ", "Ho'olheyak", "霍尔海雅"],
        "苦艾": ["アブサント", "Absinthe", "苦艾"],
        "苇草": ["リード", "Reed", "苇草"],
        "年": ["ニェン", "Nian", "年"],
        "令": ["リィン", "Ling", "令"],
        "澄闪": ["澄闪"],
        "鸿雪": ["鸿雪"],
        "安洁莉娜": ["アンジェリーナ", "Angelina", "安洁莉娜"],
        "黑键": ["黑键"],
        "逻各斯": ["逻各斯"],
        "忍冬": ["忍冬"],
        "和弦": ["和弦"],
        "阿尔图罗": ["阿尔图罗"],
        "W": ["W"],
        "Mon3tr": ["Mon3tr"],
        "琴柳": ["琴柳"],
        "刻俄柏": ["刻俄柏"],
        "瑕光": ["瑕光"],
        "晓歌": ["晓歌"],
        "斥罪": ["斥罪"],
        "多萝西": ["多萝西"],
        "临光": ["临光"],
        "桑葚": ["桑葚"],
        "艾丽妮": ["艾丽妮"],
        "隐德来希": ["隐德来希"],
        "佩佩": ["佩佩"],
        "莎草": ["莎草"],
        "阿斯卡纶": ["阿斯卡纶"],
        "幽灵鲨": ["幽灵鲨"],
        "鞭刃": ["鞭刃"],
        "阿罗玛": ["アロマ", "Aroma", "阿罗玛"],
        "均": ["均"],
        "颉": ["颉"],
        "遥": ["遥"],
    },
    "明日方舟：终末地": {
        "佩丽卡": ["ペリカ", "Perlica", "佩丽卡"],
        "洛茜": ["ロッシ", "Rossi", "洛茜"],
        "庄方宜": ["庄方宜"],
        "管理员": ["管理员", "Endministrator", "エンドミニストレーター"],
        "陈千语": ["陈千语", "チェン・センユー", "Chen Qianyu"],
        "李织烟": ["李织烟"],
        "汤汤": ["汤汤"],
        "诀": ["诀"],
    },
    "蔚蓝档案": {
        "阿罗娜": ["アロナ", "Arona", "阿罗娜"],
        "白子": ["シロコ", "Shiroko", "白子"],
        "星野": ["ホシノ", "Hoshino", "星野"],
        "爱丽丝": ["アリス", "Aris", "爱丽丝"],
        "优香": ["ユウカ", "Yuuka", "优香"],
        "未花": ["ミカ", "Mika", "未花"],
        "梓": ["アズサ", "Azusa", "梓"],
        "日奈": ["ヒナ", "Hina", "日奈"],
        "芹香": ["セリカ", "Serika", "芹香"],
        "野宫": ["ノノミ", "Nonomi", "野宫"],
        "佳代子": ["カヨコ", "Kayoko", "佳代子"],
        "睦月": ["ムツキ", "Mutsuki", "睦月"],
        "晴奈": ["ハルナ", "Haruna", "晴奈"],
        "伊织": ["イオリ", "Iori", "伊织"],
        "日富美": ["ヒフミ", "Hifumi", "日富美"],
        "圣园未花": ["聖園ミカ", "圣园未花", "Mika"],
        "早濑优香": ["早瀬ユウカ", "早濑优香", "Yuuka"],
        "龙华妃咲": ["竜華キサキ", "龙华妃咲", "Kisaki"],
    },
    "原神": {
        "胡桃": ["フータオ", "HuTao", "胡桃"],
        "甘雨": ["甘雨", "Ganyu"],
        "雷电将军": ["雷電将軍", "RaidenShogun", "雷电将军"],
        "纳西妲": ["ナヒーダ", "Nahida", "纳西妲"],
        "芙宁娜": ["フリーナ", "Furina", "芙宁娜"],
        "神里绫华": ["神里綾華", "KamisatoAyaka", "神里绫华"],
        "八重神子": ["八重神子", "YaeMiko"],
        "刻晴": ["刻晴", "Keqing"],
        "莫娜": ["モナ", "Mona", "莫娜"],
        "夜兰": ["夜蘭", "Yelan", "夜兰"],
        "妮露": ["ニィロウ", "Nilou", "妮露"],
        "荧": ["蛍", "Lumine", "荧"],
        "派蒙": ["パイモン", "Paimon", "派蒙"],
        "申鹤": ["申鶴", "Shenhe", "申鹤"],
        "钟离": ["鍾離", "Zhongli", "钟离"],
    },
    "崩坏：星穹铁道": {
        "花火": ["花火", "Sparkle"],
        "流萤": ["蛍", "ホタル", "Firefly", "流萤"],
        "黄泉": ["黄泉", "Acheron"],
        "镜流": ["鏡流", "Jingliu", "镜流"],
        "卡芙卡": ["カフカ", "Kafka", "卡芙卡"],
        "三月七": ["三月なのか", "March7th", "三月七"],
        "丹恒": ["丹恒", "DanHeng"],
        "符玄": ["符玄", "FuXuan"],
        "银狼": ["銀狼", "SilverWolf", "银狼"],
        "知更鸟": ["ロビン", "Robin", "知更鸟"],
        "阮·梅": ["ルアン・メイ", "RuanMei", "阮·梅"],
        "砂金": ["アベンチュリン", "Aventurine", "砂金"],
        "托帕": ["トパーズ", "Topaz", "托帕"],
    },
    "鸣潮": {
        "长离": ["チャンリ", "Changli", "长离"],
        "今汐": ["ジンシ", "Jinhsi", "今汐"],
        "守岸人": ["ショアキーパー", "Shorekeeper", "守岸人"],
        "吟霖": ["インリン", "Yinlin", "吟霖"],
        "鉴心": ["鑑心", "Jianxin", "鉴心"],
        "忌炎": ["忌炎", "Jiyan"],
        "珂莱塔": ["カルロッタ", "Carlotta", "珂莱塔"],
        "椿": ["椿", "Camellya"],
        "折枝": ["折枝", "Zhezhi"],
        "相里要": ["相里要", "XiangliYao"],
    },
    "绝区零": {
        "雅": ["雅", "Miyabi"],
        "朱鸢": ["朱鳶", "ZhuYuan", "朱鸢"],
        "青衣": ["青衣", "Qingyi"],
        "简": ["ジェーン", "Jane", "简"],
        "柏妮思": ["バーニス", "Burnice", "柏妮思"],
        "凯撒": ["シーザー", "Caesar", "凯撒"],
        "露西": ["ルーシー", "Lucy", "露西"],
        "安比": ["アンビー", "Anby", "安比"],
        "妮可": ["ニコ", "Nicole", "妮可"],
    },
    "碧蓝航线": {
        "企业": ["エンタープライズ", "Enterprise", "企业"],
        "贝尔法斯特": ["ベルファスト", "Belfast", "贝尔法斯特"],
        "大凤": ["大鳳", "Taihou", "大凤"],
        "信浓": ["信濃", "Shinano", "信浓"],
        "赤城": ["赤城", "Akagi"],
        "加贺": ["加賀", "Kaga", "加贺"],
        "高雄": ["高雄", "Takao"],
        "爱宕": ["愛宕", "Atago", "爱宕"],
    },
    "少女前线": {
        "内格夫": ["ネゲヴ", "Negev", "内格夫"],
        "春田": ["春田", "Springfield"],
        "HK416": ["HK416"],
        "UMP45": ["UMP45"],
        "AR15": ["AR15"],
        "M4A1": ["M4A1"],
    },
    "Fate/Grand Order": {
        "阿尔托莉雅": ["アルトリア", "Artoria", "阿尔托莉雅"],
        "玛修": ["マシュ", "Mash", "玛修"],
        "伊莉雅": ["イリヤ", "Illya", "伊莉雅"],
        "远坂凛": ["遠坂凛", "RinTohsaka", "远坂凛"],
    },
    "BanG Dream!": {
        "高松灯": ["高松燈", "高松灯", "TomoriTakamatsu"],
        "千早爱音": ["千早愛音", "千早爱音", "AnonChihaya"],
        "长崎素世": ["長崎そよ", "长崎素世", "SoyoNagasaki"],
        "椎名立希": ["椎名立希", "TakiShiina"],
        "要乐奈": ["要楽奈", "要乐奈", "RanaKaname"],
        "丰川祥子": ["豊川祥子", "丰川祥子", "SakikoTogawa"],
        "若叶睦": ["若葉睦", "若叶睦", "MutsumiWakaba"],
        "三角初华": ["三角初華", "三角初华", "UikaMisumi"],
        "八幡海铃": ["八幡海鈴", "八幡海铃", "UmiriYahata"],
        "祐天寺若麦": ["祐天寺若麦", "NyamuYutenji"],
    },
    "孤独摇滚!": {
        "后藤一里": ["後藤ひとり", "后藤一里", "HitoriGotoh"],
        "伊地知虹夏": ["伊地知虹夏", "NijikaIjichi"],
        "山田凉": ["山田リョウ", "山田凉", "RyoYamada"],
        "喜多郁代": ["喜多郁代", "IkuyoKita"],
    },
    "学园偶像大师": {
        "藤田琴音": ["藤田ことね", "藤田琴音", "KotoneFujita"],
        "花海咲季": ["花海咲季", "SakiHanami"],
        "月村手毬": ["月村手毬", "TemariTsukimura"],
    },
    "碧蓝幻想": {
        "姬塔": ["ジータ", "Djeeta", "姬塔"],
        "露莉亚": ["ルリア", "Lyria", "露莉亚"],
        "卡塔莉娜": ["カタリナ", "Katalina", "卡塔莉娜"],
    },
    "Re:从零开始的异世界生活": {
        "雷姆": ["レム", "Rem", "雷姆"],
        "拉姆": ["ラム", "Ram", "拉姆"],
        "爱蜜莉雅": ["エミリア", "Emilia", "爱蜜莉雅"],
        "贝阿朵莉丝": ["ベアトリス", "Beatrice", "贝阿朵莉丝"],
    },
    "我推的孩子": {
        "星野爱": ["星野アイ", "星野爱", "AiHoshino"],
        "星野露比": ["星野ルビー", "星野露比", "RubyHoshino"],
        "星野阿库亚": ["星野アクア", "星野阿库亚", "AquaHoshino"],
    },
    "无职转生": {
        "洛琪希": ["ロキシー", "Roxy", "洛琪希"],
        "艾莉丝": ["エリス", "Eris", "艾莉丝"],
        "希露菲叶特": ["シルフィエット", "Sylphiette", "希露菲叶特"],
    },
    "不时轻声地以俄语遮羞的邻座艾莉同学": {
        "艾莉": ["アーリャ", "Alya", "艾莉"],
        "周防有希": ["周防有希", "YukiSuou"],
    },
    "关于邻家的天使大人": {
        "椎名真昼": ["椎名真昼", "MahiruShiina"],
        "藤宫周": ["藤宮周", "藤宫周", "AmaneFujimiya"],
    },
    "VOCALOID": {
        "初音未来": ["初音ミク", "初音未来", "HatsuneMiku", "Hatsune Miku"],
        "镜音铃": ["鏡音リン", "镜音铃", "KagamineRin"],
        "镜音连": ["鏡音レン", "镜音连", "KagamineLen"],
        "巡音流歌": ["巡音ルカ", "巡音流歌", "MegurineLuka"],
    },
    "游戏王": {
        "青眼白龙": ["青眼の白龍", "青眼白龙", "BlueEyesWhiteDragon"],
        "黑魔导": ["ブラック・マジシャン", "黑魔导", "DarkMagician"],
    },
}

# ---------------------------------------------------------------- R18 与通用

R18_TAGS = {
    "中出し", "中出", "溢れ精液", "精液", "NTR", "寝取られ", "BBC", "QOS",
    "フェラ", "フェラチオ", "口交", "おっぱい", "巨乳", "爆乳", "美乳",
    "極上の乳", "極上の女体", "魅惑の谷間", "魅惑のふともも",
    "舐め回したい穴", "揉みしだきたい乳", "セックス", "sex", "乱交",
    "輪姦", "レイプ", "妊娠", "露出", "全裸", "裸体", "事後", "手コキ",
    "足コキ", "足交", "パイズリ", "正常位", "後背位", "潮吹き", "ロリ",
    "loli", "ヘテロ", "腹ボコ", "ねじ込みたい尻", "人妻", "スパンキング",
    "陵辱", "調教", "触手", "アナル", "お尻", "尻", "絶頂", "敗北",
    "黒スト", "黒タイツ", "白タイツ", "R-18G", "R18G", "女体化",
}

R18_KEYWORDS = (
    "中出", "精液", "フェラ", "口交", "セックス", "sex", "巨乳", "おっぱい",
    "乳首", "NTR", "寝取", "レイプ", "乱交", "輪姦", "露出", "全裸", "裸体",
    "妊娠", "パイズリ", "足コキ", "手コキ", "潮吹", "触手", "調教", "陵辱",
    "アナル", "スパンキング", "ロリ", "loli", "ヘテロ", "腹ボコ", "絶頂",
    "QOS", "BBC",
)

OTHER_TERMS: dict[str, str] = {
    "R-18": "R-18", "R18": "R18", "漫画": "漫画", "AI生成": "AI生成",
    "AIイラスト": "AI插画", "AI": "AI", "NovelAI": "NovelAI", "3DCG": "3DCG",
    "插画": "插画", "动图": "动图", "うごイラ": "动图", "日常": "日常",
    "女の子": "女孩", "少女": "少女", "美少女": "美少女", "成女": "成女",
    "百合": "百合", "水着": "泳装", "制服": "制服", "裸足": "裸足",
    "キス": "接吻", "白髪": "白发", "金髪": "金发", "黒髪": "黑发",
    "眼鏡": "眼镜", "笑顔": "笑容", "風景": "风景", "背景": "背景",
    "オリジナル": "原创", "fanart": "同人图", "boyslove": "BL",
    "catfight": "猫斗", "ff": "最终幻想", "MOTHER": "地球冒险",
}

# ---------------------------------------------------------------- 其他分组规则
# 每组 (小类, 合并后的显示名, 关键词)。关键词按顺序匹配，先命中先归类；
# 英文/数字关键词按整词匹配，避免 "ai" 命中 "maid" 之类。
OTHER_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("文字语言", "中文", (
        "中文", "中国語", "chinese", "简体", "繁体", "簡体", "繁體", "简中", "繁中",
    )),
    ("文字语言", "英文", ("英語", "英文", "english")),
    ("文字语言", "日文", ("日本語", "日文", "japanese")),
    ("文字语言", "韩文", ("韓国語", "韩文", "korean", "한국")),
    ("文字语言", "翻译", ("翻訳", "翻译", "translation", "translate", "字幕")),
    ("文字语言", "台词", ("セリフ", "台詞", "台词", "会話", "对话", "monologue")),
    ("文字语言", "文字", ("文字", "ロゴ", "typography", "text")),
    ("AI", "AI生成", (
        "ai", "ai生成", "aiイラスト", "novelai", "stable diffusion",
        "midjourney", "ai-art",
    )),
    ("作品形式", "漫画", (
        "漫画", "コミック", "comic", "manga", "同人誌", "同人志", "4コマ",
    )),
    ("作品形式", "插画", ("イラスト", "插画", "illustration")),
    ("作品形式", "单图", ("一枚絵", "单图", "single")),
    ("作品形式", "多图", ("複数枚", "多图", "multiple")),
    ("作品形式", "动图", ("うごイラ", "动图", "gif", "アニメーション")),
    ("分级", "R18", ("r-18", "r18", "成人向")),
    ("原创与二创", "原创", ("オリジナル", "原创", "original")),
    ("原创与二创", "同人二创", (
        "fanart", "ファンアート", "二次創作", "二次创作", "版権", "同人",
    )),
    ("画面元素", "姿势", (
        "ポーズ", "pose", "立ち姿", "座り", "寝そべり", "振り向き",
    )),
    ("画面元素", "服装", (
        "服装", "コスチューム", "衣装", "制服", "水着", "私服", "着物",
        "浴衣", "ドレス", "メイド", "ナース", "セーラー服", "体操服",
        "軍服", "スーツ", "ニーソ", "コート", "バニーガール", "バニー",
        "パジャマ", "戦闘服", "レオタード",
    )),
    ("画面元素", "背景", (
        "背景", "風景", "风景", "landscape", "scenery", "building",
    )),
    ("画面元素", "表情", (
        "表情", "笑顔", "微笑", "照れ", "泣き", "涙", "怒り", "驚き",
        "無表情", "expression", "smile",
    )),
    ("画面元素", "发型", (
        "髪", "发型", "hair", "ツインテール", "ポニーテール", "ロングヘア",
        "ショートヘア", "おさげ", "前髪",
    )),
    ("画面元素", "瞳色", ("瞳", "オッドアイ", "eyes", "eye color")),
    ("风格技法", "线稿", ("線画", "线稿", "lineart", "line art", "ラフ", "下書き")),
    ("风格技法", "上色", (
        "カラー", "彩色", "上色", "厚塗り", "水彩", "油絵", "アニメ塗り",
    )),
    ("风格技法", "3DCG", ("3dcg", "3d")),
    ("风格技法", "像素", ("ドット絵", "像素", "pixel")),
]

OTHER_SUBGROUP_ORDER = [
    "作品形式", "AI", "分级", "原创与二创", "画面元素", "风格技法",
    "文字语言", "长尾杂项",
]

# ---------------------------------------------------------------- 构建索引


def _norm(value: str) -> str:
    return " ".join(str(value or "").strip().lower().replace("_", " ").split())


SOURCE_ALIASES: dict[str, str] = {}
for _canonical, _aliases in SOURCE_GROUPS.items():
    for _alias in _aliases:
        SOURCE_ALIASES[_norm(_alias)] = _canonical

CHARACTERS: dict[str, tuple[str, str]] = {}
for _source, _chars in CHARACTER_GROUPS.items():
    for _chinese, _aliases in _chars.items():
        for _alias in set(_aliases) | {_chinese}:
            CHARACTERS[_norm(_alias)] = (_source, _chinese)

TRANSLATIONS: dict[str, str] = {}
for _key, _value in SOURCE_ALIASES.items():
    TRANSLATIONS[_key] = _value
for _key, (_source, _chinese) in CHARACTERS.items():
    TRANSLATIONS[_key] = _chinese
for _key in R18_TAGS:
    TRANSLATIONS.setdefault(_norm(_key), _key)
for _key, _value in OTHER_TERMS.items():
    TRANSLATIONS[_norm(_key)] = _value

R18_KEYS = {_norm(item) for item in R18_TAGS}
_BASE_TRANSLATIONS = dict(TRANSLATIONS)
CATEGORY_OVERRIDES: dict[str, tuple[str, str]] = {}

_PAREN_RE = re.compile(r"^(.*?)[（(]([^）)]+)[）)]$")

SOURCE_COLORS = [
    "#4f7cff", "#3a9d7a", "#8a63d2", "#b9823e", "#2f9aa8",
    "#c05a7a", "#6b7f3a", "#5d6bb0", "#a35d3d", "#3f8f8f",
]
R18_COLOR = "#d9536f"
OTHER_COLOR = "#7a8699"


def translation_for(tag: str) -> str:
    key = _norm(tag)
    if key in TRANSLATIONS:
        return TRANSLATIONS[key]
    matched = _PAREN_RE.match(str(tag or "").strip())
    if matched:
        base = matched.group(1).strip()
        return TRANSLATIONS.get(_norm(base), "")
    return ""


def display_tag(tag: str) -> str:
    translation = translation_for(tag)
    if translation and translation.casefold() != str(tag).casefold():
        return "%s（%s）" % (tag, translation)
    return str(tag)


def _is_r18(tag: str) -> bool:
    key = _norm(tag)
    if key in (_norm("R-18"), _norm("R18")):
        return False
    if key in R18_KEYS:
        return True
    lowered = str(tag or "").casefold()
    return any(keyword.casefold() in lowered for keyword in R18_KEYWORDS)


GENERIC_TAGS = {
    _norm(item)
    for item in (
        "漫画", "AI生成", "AIイラスト", "AI", "NovelAI", "3DCG", "イラスト",
        "插画", "动图", "うごイラ", "日常", "オリジナル", "fanart", "落書き",
        "練習", "模写", "線画", "モノクロ", "カラー", "版権", "二次創作",
        "背景", "風景", "構図", "ポーズ", "立ち絵", "一枚絵", "女の子",
        "男の子", "少女", "美少女", "成女", "百合", "水着", "制服", "裸足",
        "キス", "白髪", "金髪", "黒髪", "眼鏡", "笑顔", "R-18", "R18",
    )
}


def _suffix_source(tag: str) -> str:
    """从「角色（原作品）」括号中提取原作品；过滤 R18 与通用描述。"""
    matched = _PAREN_RE.match(str(tag or "").strip())
    if not matched:
        return ""
    suffix = matched.group(2).strip()
    key = _norm(suffix)
    if not key or len(key) < 2 or len(key) > 60:
        return ""
    if key in SOURCE_ALIASES:
        return SOURCE_ALIASES[key]
    if key in GENERIC_TAGS or key in R18_KEYS:
        return ""
    if any(keyword.casefold() in suffix.casefold() for keyword in R18_KEYWORDS):
        return ""
    return ""


def source_for_tag(tag: str) -> str:
    key = _norm(tag)
    if key in SOURCE_ALIASES:
        return SOURCE_ALIASES[key]
    return _suffix_source(tag)


def infer_tag_sources(works) -> dict[str, str]:
    """通过共现关系把没有括号后缀的角色 Tag 归到原作品。

    只在某个原作品占比 >=85% 且至少出现 3 次时才推断，避免把通用 Tag
    错归到作品下面。
    """
    if not works:
        return {}
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for work in works:
        tags = [str(tag) for tag in getattr(work, "tags", []) if str(tag).strip()]
        sources = {source for tag in tags if (source := source_for_tag(tag))}
        if not sources:
            continue
        for tag in tags:
            key = _norm(tag)
            if not key or key in GENERIC_TAGS:
                continue
            if key in SOURCE_ALIASES or key in CHARACTERS or _is_r18(tag):
                continue
            if _PAREN_RE.match(tag):
                continue
            for source in sources:
                counts[tag][source] += 1
    inferred: dict[str, str] = {}
    for tag, per_source in counts.items():
        total = sum(per_source.values())
        if total < 3:
            continue
        source, source_count = max(per_source.items(), key=lambda item: item[1])
        if source_count >= 3 and source_count / total >= 0.85:
            inferred[tag] = source
    return inferred


def classify_tag(tag: str) -> tuple[str, str]:
    """返回 (分类名, 子分组名)。分类名可能是原作品、R18、其他。"""
    key = _norm(tag)
    if key in CATEGORY_OVERRIDES:
        return CATEGORY_OVERRIDES[key]
    if key in SOURCE_ALIASES:
        return SOURCE_ALIASES[key], "作品"
    if key in CHARACTERS:
        return CHARACTERS[key][0], "角色"
    matched = _PAREN_RE.match(str(tag or "").strip())
    if matched:
        base = matched.group(1).strip()
        base_entry = CHARACTERS.get(_norm(base))
        if base_entry:
            return base_entry[0], "角色"
        suffix = matched.group(2).strip()
        source = SOURCE_ALIASES.get(_norm(suffix))
        if source:
            return source, "角色"
        suffix_source = _suffix_source(tag)
        if suffix_source:
            return suffix_source, "角色"
    if _is_r18(tag):
        return "R18", "R18"
    return "其他", "其他"


def _match_key(norm_tag: str, key: str) -> bool:
    key = key.casefold().strip()
    if not key:
        return False
    if not key.isascii():
        return key in norm_tag
    start = 0
    while True:
        index = norm_tag.find(key, start)
        if index < 0:
            return False
        before = norm_tag[index - 1] if index > 0 else " "
        end = index + len(key)
        after = norm_tag[end] if end < len(norm_tag) else " "
        if not (before.isascii() and before.isalnum()) and not (
            after.isascii() and after.isalnum()
        ):
            return True
        start = index + 1


def other_group_for(tag: str) -> tuple[str, str]:
    """把「其他」Tag 归入小类与合并后的显示名。"""
    norm_tag = _norm(tag)
    for subgroup, label, keys in OTHER_RULES:
        for key in keys:
            if _match_key(norm_tag, key):
                return subgroup, label
    return "长尾杂项", display_tag(tag)


def _group_key(section: str, subgroup: str, key_label: str) -> str:
    return "%s\x1f%s\x1f%s" % (section, subgroup, key_label)


def _character_label(tag: str) -> str:
    entry = CHARACTERS.get(_norm(tag))
    if entry:
        return entry[1]
    matched = _PAREN_RE.match(str(tag or "").strip())
    if matched:
        base = matched.group(1).strip()
        if base:
            base_entry = CHARACTERS.get(_norm(base))
            if base_entry:
                return base_entry[1]
            return display_tag(base)
    return display_tag(tag)


def build_tag_sections(
    tag_counts: dict[str, int],
    inferred_sources: dict[str, str] | None = None,
    work_tag_sets: list[set[str]] | None = None,
) -> list[dict]:
    """把 Tag 计数整理成合并后的分组。

    每个分组只表示一个可选对象：原作品分组（含全部别名与角色）、单个角色、
    R18 分组或「其他」小类中的合并分组。分组计数按作品集合求并集。
    """
    inferred_sources = inferred_sources or {}
    groups: dict[str, dict] = {}
    tag_group: dict[str, str] = {}
    tag_section: dict[str, str] = {}
    works_tags: dict[str, list[str]] = defaultdict(list)

    def bucket(section: str, subgroup: str, key_label: str, label: str) -> dict:
        key = _group_key(section, subgroup, key_label)
        item = groups.get(key)
        if item is None:
            item = {
                "key": key,
                "section": section,
                "title": subgroup,
                "label": label,
                "tags": [],
                "members": [],
                "all": False,
            }
            groups[key] = item
        return item

    for tag, count in tag_counts.items():
        tag = str(tag)
        category, kind = classify_tag(tag)
        if (
            category == "其他"
            and tag in inferred_sources
            and _norm(tag) not in CATEGORY_OVERRIDES
        ):
            category, kind = inferred_sources[tag], "角色"
        if category == "R18":
            item = bucket("R18", "R18", _norm(tag), display_tag(tag))
        elif category == "其他":
            subgroup, label = other_group_for(tag)
            key_label = tag if subgroup == "长尾杂项" else label
            item = bucket("其他", subgroup, key_label, label)
        elif kind == "作品":
            works_tags[category].append(tag)
            tag_section[tag] = category
            continue
        else:
            item = bucket(category, "角色", _character_label(tag), _character_label(tag))
        item["tags"].append(tag)
        item["members"].append((tag, int(count)))
        tag_group[tag] = item["key"]
        tag_section[tag] = item["section"]

    all_keys: dict[str, str] = {}
    source_sections = set(works_tags)
    source_sections.update(
        item["section"]
        for item in groups.values()
        if item["section"] not in ("R18", "其他")
    )
    for section in source_sections:
        key = _group_key(section, "作品", "全部")
        tags = list(works_tags.get(section, []))
        members = [(tag, int(tag_counts.get(tag, 0))) for tag in tags]
        for item in list(groups.values()):
            if item["section"] == section:
                tags.extend(item["tags"])
                members.extend(item["members"])
        groups[key] = {
            "key": key,
            "section": section,
            "title": "作品",
            "label": section,
            "tags": tags,
            "members": members,
            "all": True,
        }
        all_keys[section] = key
        for tag in works_tags.get(section, []):
            tag_group[tag] = key
            tag_section[tag] = section

    key_counts = {key: 0 for key in groups}
    section_counts: dict[str, int] = defaultdict(int)
    section_titles = {item["section"] for item in groups.values()}
    works_total = 0
    if work_tag_sets:
        for tags in work_tag_sets:
            seen_keys: set[str] = set()
            seen_sections: set[str] = set()
            has_source = False
            for tag in tags:
                key = tag_group.get(tag)
                if key:
                    seen_keys.add(key)
                    seen_sections.add(groups[key]["section"])
                section = tag_section.get(tag)
                if section and section not in ("R18", "其他"):
                    has_source = True
            for key in seen_keys:
                key_counts[key] += 1
            for section in seen_sections:
                section_counts[section] += 1
            works_total += 1 if has_source else 0
    else:
        for key, item in groups.items():
            key_counts[key] = sum(count for _tag, count in item["members"])
        for section in section_titles:
            total = 0
            for key, item in groups.items():
                if item["section"] != section:
                    continue
                if item["all"]:
                    total = sum(count for _tag, count in item["members"])
                    break
                total += key_counts.get(key, 0)
            section_counts[section] = total
        works_total = sum(
            section_counts.get(title, 0)
            for title in section_titles
            if title not in ("R18", "其他")
        )
    for section, key in all_keys.items():
        key_counts[key] = section_counts.get(section, key_counts.get(key, 0))

    for key, item in groups.items():
        item["count"] = int(key_counts.get(key, 0))
        item["members"].sort(key=lambda pair: (-pair[1], pair[0].casefold()))
        item["tags"] = list(dict.fromkeys(item["tags"]))

    def group_order(item: dict) -> tuple:
        if item["all"]:
            return (0, -item["count"], "")
        if item["section"] == "其他":
            subgroup = item["title"]
            index = (
                OTHER_SUBGROUP_ORDER.index(subgroup)
                if subgroup in OTHER_SUBGROUP_ORDER
                else len(OTHER_SUBGROUP_ORDER)
            )
            return (index, -item["count"], item["label"].casefold())
        return (1, -item["count"], item["label"].casefold())

    def sort_groups(items: list[dict]) -> list[dict]:
        if items and items[0]["section"] == "其他":
            return sorted(items, key=group_order)
        return sorted(
            items,
            key=lambda item: (
                0 if item["all"] else 1,
                -item["count"],
                item["label"].casefold(),
            ),
        )

    sections: list[dict] = []
    sources = [title for title in section_titles if title not in ("R18", "其他")]
    sources.sort(key=lambda title: (-section_counts.get(title, 0), title))
    work_groups: list[dict] = []
    for source in sources:
        total = int(section_counts.get(source, 0))
        if total <= 0:
            continue
        work = groups[all_keys[source]]
        children = sorted(
            (
                item
                for item in groups.values()
                if item["section"] == source and not item["all"]
            ),
            key=lambda item: (-item["count"], item["label"].casefold()),
        )
        work["section"] = "原作品"
        work["origin"] = source
        work["count"] = total
        work["children"] = children
        for child in children:
            child["section"] = "原作品"
            child["origin"] = source
        work_groups.append(work)
    work_groups.sort(key=lambda item: (-item["count"], item["label"].casefold()))
    if work_groups:
        sections.append(
            {
                "title": "原作品",
                "kind": "works",
                "color": SOURCE_COLORS[0],
                "total": int(works_total),
                "all_key": "",
                "groups": work_groups,
            }
        )
    for title, color, kind in (("R18", R18_COLOR, "r18"), ("其他", OTHER_COLOR, "other")):
        items = [item for item in groups.values() if item["section"] == title]
        if not items:
            continue
        sections.append(
            {
                "title": title,
                "kind": kind,
                "color": color,
                "total": section_counts.get(title, 0),
                "all_key": "",
                "groups": sort_groups(items),
            }
        )
    return sections


# ---------------------------------------------------------------- 覆盖与导出


def _clean_group(section: str, group: str) -> str:
    if section == "R18":
        return "R18"
    if section == "其他":
        return "其他"
    return group if group in ("作品", "角色") else "作品"


def apply_overrides(data: dict | None) -> None:
    """把用户导入的翻译/分类覆盖合并到内置词典。"""
    TRANSLATIONS.clear()
    TRANSLATIONS.update(_BASE_TRANSLATIONS)
    CATEGORY_OVERRIDES.clear()
    if not isinstance(data, dict):
        return
    translations = data.get("translations")
    if isinstance(translations, dict):
        for tag, value in translations.items():
            tag = str(tag).strip()
            value = str(value).strip()
            if tag and value:
                TRANSLATIONS[_norm(tag)] = value
    categories = data.get("categories")
    if isinstance(categories, dict):
        for tag, value in categories.items():
            tag = str(tag).strip()
            if not tag:
                continue
            section = ""
            group = ""
            if isinstance(value, dict):
                section = str(value.get("section") or "").strip()
                group = str(value.get("group") or "").strip()
            elif isinstance(value, (list, tuple)) and len(value) >= 2:
                section = str(value[0] or "").strip()
                group = str(value[1] or "").strip()
            if section:
                CATEGORY_OVERRIDES[_norm(tag)] = (section, _clean_group(section, group))


def load_overrides(path: str | Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_overrides(path: str | Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "translations": data.get("translations") or {},
        "categories": data.get("categories") or {},
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def export_tags_csv(
    path: str | Path,
    tag_counts: dict[str, int],
    sections: list[dict] | None = None,
) -> dict:
    """导出全部 Tag；只写文件，不向界面或日志输出 Tag 内容。"""
    section_map: dict[str, tuple[str, str]] = {}
    for section in sections or []:
        default_title = str(section.get("title") or "")
        for group in section.get("groups") or []:
            group_title = str(group.get("title") or "")
            title = str(group.get("origin") or default_title)
            for item in group.get("tags") or []:
                tag = item[0] if isinstance(item, (list, tuple)) else item
                section_map[str(tag)] = (title, group_title)
            for child in group.get("children") or []:
                child_title = str(child.get("origin") or title)
                for item in child.get("tags") or []:
                    tag = item[0] if isinstance(item, (list, tuple)) else item
                    section_map[str(tag)] = (child_title, "角色")

    rows = sorted(
        tag_counts.items(),
        key=lambda item: (-int(item[1]), display_tag(item[0]).casefold()),
    )
    total = r18 = other = missing_translation = 0
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["标签", "作品数", "分类", "子类", "中文翻译", "是否R18", "是否非中文"])
        for tag, count in rows:
            tag = str(tag)
            category, group = section_map.get(tag) or classify_tag(tag)
            translation = translation_for(tag)
            if translation.casefold() == tag.casefold():
                translation = ""
            is_r18 = category == "R18" or _is_r18(tag)
            non_cn = not _has_cjk(tag)
            writer.writerow([
                tag,
                int(count),
                category,
                group,
                translation,
                "是" if is_r18 else "",
                "是" if non_cn else "",
            ])
            total += 1
            r18 += 1 if is_r18 else 0
            other += 1 if category == "其他" else 0
            missing_translation += 1 if non_cn and not translation else 0
    return {
        "total": total,
        "r18": r18,
        "other": other,
        "missing_translation": missing_translation,
    }


def import_tags_csv(path: str | Path) -> tuple[dict, int]:
    """读取导出的 CSV，返回覆盖数据和导入行数。"""
    path = Path(path)
    translations: dict[str, str] = {}
    categories: dict[str, dict] = {}
    imported = 0
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            tag = str(row.get("标签") or row.get("tag") or row.get("Tag") or "").strip()
            if not tag:
                continue
            translation = str(
                row.get("中文翻译") or row.get("translation") or row.get("Translation") or ""
            ).strip()
            section = str(row.get("分类") or row.get("section") or row.get("Section") or "").strip()
            group = str(row.get("子类") or row.get("group") or row.get("Group") or "").strip()
            if translation and translation.casefold() != tag.casefold():
                translations[tag] = translation
            if section:
                categories[tag] = {
                    "section": section,
                    "group": _clean_group(section, group),
                }
            imported += 1
    return {"translations": translations, "categories": categories}, imported
