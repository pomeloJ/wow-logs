"""冒險動態: a character's own feed, written by itself. What a character did is cut into stretches of play,
and each stretch worth telling becomes a post: a picture a model paints, a few lines a model writes
as the character, and the numbers of the stretch as the game recorded them.

When a post is made (nobody presses anything):

* a stretch of play ends where nothing was recorded for GAP (45 minutes); a stretch is told once it
  has ended, and only if something happened in it (worth): a level, a boss, an achievement, two
  quests or ten kills. That post is its 日記 (diary);
* a long stretch (LONG, two hours) is also looked into: every dungeon run in it with a boss fought
  is a 副本戰報 of its own (runs of the same dungeon one after another are one post), and the
  levels gained in it are one 里程碑.

Only the characters the owner switched on are told (settings, kept with the narration's:
feed_characters), and only stretches of the last few days, so switching a character on does not
tell its whole past. What a post needs from outside is asked for with the narration's own
language-model settings (studio.py): the words from its model, the picture from `feed_image_model`
through the same chat-completions address (Poe answers with the picture's address). What is sent
out: the character's name, race and class, the names of the party's members, and what they did.
Never chat. A post that could not be made is tried again a few times, then left as failed.

Two things make it more than a log. 補一句: under a post its owner may say what really happened (what no
record shows: "I pulled the wrong pack myself"); the post is then written and painted again with that as
the truth, and stays up as it was until the new one is ready. 連續劇: a post knows the ones before it.
The writer is given the threads that run through the character's diaries (threads: the same dungeon
again, nights in a row with the same companion or in the same zone, dying again where it died, a boss
lost to before and felled now), the last posts' words (so a joke is carried on, not told twice) and
the line the last one ended on as a promise for next time (hook).

Who reads the feed: the person whose characters they are (their sync tokens, their signed-in
browser) and the server's own tokens. Not sharing links, voice tokens or friends.
"""
import io
import json
import math
import os
import random
import re
import secrets
import shutil
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

from . import narration
from .admin import local_only
from . import dbconn

HERE = os.path.dirname(os.path.abspath(__file__))
GAP = 45 * 60                 # seconds with nothing recorded that end a stretch of play
LONG = 2 * 3600               # a stretch this long is also looked into for posts of its own
DAYS = 3                      # how far back stretches are told by themselves
TRIES = 3
EVERY = 300                   # seconds between two looks for stretches that ended
BACK = 14                     # days a character made by hand is looked back over for what is still untold
BATCH = 5                     # posts one 開始製作 writes (the newest untold)
QUIET = 20                    # minutes a stretch with little in it must last to be told after a long silence
SILENCE = 18 * 3600           # seconds since the last post after which such a stretch is told all the same
IDLE = ("WEATHER_CHANGED", "CHAT_MESSAGE", "SESSION_START", "MAP_RECT", "MAP_SCREENSHOT", "AI_SCREENSHOT",
        "CLEAN_SCREENSHOT", "AUTO_SCREENSHOT", "TERRAIN")   # not play
KINDS = {"diary": "日記", "dungeon": "副本戰報", "level": "里程碑"}
# 增益 a reader may give a post (the names of World of Warcraft's own buffs); the key is what is kept
BUFFS = {"fortitude": "真言術：韌", "wild": "野性印記", "intellect": "秘法智慧", "kings": "王者祝福", "shout": "戰鬥怒吼",
         "windfury": "風怒圖騰", "trueshot": "強擊光環", "soulstone": "靈魂石", "fed": "進食充分",
         "weak": "靈魂虛弱", "lost": "迷路", "drunk": "醉醺醺", "sheep": "變羊術"}
DEBUFFS = {"weak", "lost", "drunk", "sheep"}         # 減益: for fun, given like a buff (a night of dying, of wandering…)
BUFF_DAYS = 1                                        # a buff fades (shown grey) a day after it was last cast; cast again, it is lit again
# 稱號: a character's, from the buff its posts were given most, once it is given TITLE_AT times (a tie: the one first in BUFFS)
TITLES = {"fortitude": "堅韌的", "wild": "野性的", "intellect": "睿智的", "kings": "王者", "shout": "狂吼者",
          "windfury": "風怒的", "trueshot": "神射手", "soulstone": "不死的", "fed": "吃貨",
          "weak": "屢敗屢戰的", "lost": "迷途的", "drunk": "醉鬼", "sheep": "咩咩叫的"}
TITLE_AT = 3
TONES = {            # key: (name, how the words are written). Say what to do, not sample lines: a line given is taken word for word
    "funny": ("幽默自嘲", "像在跟朋友講今晚的蠢事，邊講邊笑自己。挑這次最糗、最荒謬的一兩件事講到底：把自己的失誤講得很具體、"
                          "用一個意想不到的比喻或對比把它放大，講到一半自己吐槽自己，結尾再補一刀讓人笑出來。"
                          "笑點要從這次真的發生的事長出來，每則換一種自嘲的角度，不要每次都說自己是沙包、菜、廢。"),
    "brag": ("誇張吹牛", "把自己當成全艾澤拉斯最強的人在臭屁，每一句都要有吹的成分，寧可吹過頭也不要平平地講。一定要有："
                        "至少兩個荒謬到好笑的誇飾，從這次真的發生的事放大出去（一件小事讓整個地區、怪物、天氣、陣營都為我起反應，越離譜越好）；"
                        "替自己封一個響亮的稱號；一句假裝謙虛其實在炫的話；隊友寫成有幸見證我傳奇的人；"
                        "丟臉的事（陣亡、迷路、被收錢、打很久）硬拗成戰術、試煉或我故意讓的；結尾一句臭屁的宣言。"
                        "誇飾每次都要現想，不要用固定的梗（不要每則都是 NPC 發抖、手抖、鼓掌、排隊），也不要跟之前的貼文用同一個說法。"
                        "不要把行程一站一站交代，挑一兩件事吹到底。吹的是講法：地點、升級、贏輸這些發生過的事照實，讀的人一看就知道在吹。"),
    "chill": ("日常碎念", "睡前躺在床上隨手發的一則，像在跟自己講話：句子短、口語、有點懶，想到哪講到哪，"
                          "會在意一些很小的事（某個 NPC 的表情、背包又滿了、腳好痠、肚子餓），帶一點小抱怨和一點小滿足。"
                          "不用刻意搞笑也不用總結，結尾可以是一句很隨便的話或一個沒講完的念頭。"),
    "hotblood": ("中二熱血", "全力中二的熱血少年漫畫主角：每一句都要燃，像最終決戰前夕。一定要有：一個從這次的事現取的招式名或稱號，用「」大喊出來；"
                            "一段用括號寫的內心獨白（咬牙、發現自己體內的力量、想起同伴）；命運、羈絆、封印、覺醒、極限這類字眼；驚嘆號；"
                            "結尾一句燃燒的宣言或誓言。撿個東西、交個任務也要講得像拯救世界，陣亡要講成倒下前還不認輸的那一刻。"
                            "台詞每次都自己想，不要跟之前的貼文同一句。中二到底，但要真心不嘲諷。"),
    "literary": ("文青日記", "細膩、帶點感傷的散文日記，不搞笑：從一個很小、很具體的東西切進去（一個聲音、一個顏色、手上的觸感、一句 NPC 的話、"
                             "一個念頭都可以），慢慢帶到今晚的事和心裡的一點點想法；句子短而有餘韻，留白，不要解釋情緒。"
                             "開頭每則都要換一種切法，不要每次都從天氣、光線、空氣、夜色寫起，也不要照行程一站一站寫。"),
    "news": ("新聞快報", "整則寫成一段電視新聞或社會新聞，用最正經、最誇張的新聞腔報導今晚荒謬的事：一個聳動的標題式開頭、"
                         "主播轉場、現場記者的描述、路人或目擊者（可以是 NPC 或怪）的說法、專家的分析或警方的呼籲挑一兩種用；"
                         "把小事講成重大社會事件，但語氣從頭到尾都不笑。新聞的橋段每則換不同的組合，不要每次都同一套。"),
    "grumpy": ("厭世吐槽", "厭世、毒舌、對什麼都不滿的上班族口吻：把這次的事一件一件酸回去（怪、路、任務設計、飛行費、掉寶、隊友、還有自己），"
                           "用很冷的語氣講很荒謬的事，比喻要刁鑽、狠但好笑；可以抱怨到最後還是乖乖做完，那種無奈就是笑點。"
                           "嘴很壞但不罵真人，每則酸的角度要換。"),
    "crescent": ("新月詩情", "民初新月派浪漫詩人的抒情白話：輕柔、深情、有音樂感。用疊字、反覆和排比的句子造出節奏，"
                             "向風景、怪物或旅伴說話的呼告，雲彩、星光、水波、夕陽、晚風這類意象，把今晚的冒險寫成一場戀愛、一次告別或一個夢；"
                             "可以分行像短詩。疊字、呼告和意象每則都自己挑新的，不要跟之前的貼文重複，也不要抄任何現成的詩句。"
                             "浪漫到有點過頭也沒關係，但不搞笑。"),
    "wuxia": ("武俠說書", "茶館說書人拍醒木講一段武俠：把自己當成書裡的少俠，江湖、門派、內力、招式名、報名號、拱手抱拳；"
                          "打怪寫成高手過招（招式要有名字、有來有往）、組隊寫成結義、首領寫成一派掌門、陣亡寫成中了暗算、掉寶寫成得了秘笈神兵；"
                          "說書人可以插嘴評一句、賣個關子，節奏有起有落。開頭和收尾都要用說書人的口氣，但每則換不同的說法，"
                          "不要每則都是同一個開頭詞或同一句收尾，也不要照行程一站一站說。"),
    "drama": ("八點檔狗血", "臺灣八點檔鄉土劇：誤會、背叛、身世之謎、豪門恩怨，情緒滿到溢出來；怪、NPC、任務道具都可以有恩怨情仇，"
                            "要有一兩句用「」框起來、很有八點檔味的激動台詞（自己從這次的事現寫，不要用大家都聽過的那幾句），"
                            "劇情可以在最高潮的地方硬切，像下集預告。灑狗血但好笑。"),
    "stream": ("直播實況", "實況主開台的口吻，像剪成精華片段的實況：一直跟聊天室講話、回應想像中的留言和斗內，看到怪會大驚小怪，"
                           "失誤時硬拗、贏了就得意忘形，熱鬧、即時、碎念多；口頭禪和梗每則換，不要每次都同幾句。不要寫出真實的觀眾帳號。"),
    "palace": ("格格駕到", "清宮古裝喜劇裡那個闖禍不斷、天不怕地不怕的民間格格：自稱「本格格」，滿口宮廷腔又常常把成語或詩句用錯，"
                           "錯得好笑而且跟這次的事扯得上關係（每則用不同的成語，自己想）；動不動就擺出格格的架子喊人、下令，把怪當成刺客、"
                           "NPC 當成嬤嬤或侍衛、任務當成皇上的旨意；情緒來得快去得快，委屈時呼天搶地、高興時又唱又跳，熱鬧又有點狗血。"
                           "不要用任何現成連續劇的角色名字或台詞。"),
}
LOOKS = {            # key: (name, what the painter is told before the scene)
    "comic": ("搞笑漫畫", "Square 1:1 humorous cartoon illustration in the style of a funny webcomic panel: exaggerated facial expressions and "
                          "proportions, slapstick energy, bold outlines, bright saturated colors, one clear visual gag."),
    "chibi": ("Q 版貼圖", "Square 1:1 cute chibi illustration like a sticker: big heads, tiny bodies, over-the-top emotions, sweat drops and "
                          "sparkles, soft bright fantasy colors, one clear visual gag."),
    "selfie": ("自拍照", "Square 1:1 playful fantasy cartoon framed as a wide-angle selfie taken by the main character, who grins or panics "
                         "into the lens in the foreground while the chaos of the scene goes on behind; goofy, candid, bright colors."),
    "painting": ("奇幻插畫", "Square 1:1 painterly fantasy MMORPG illustration, cinematic lighting, like a snapshot posted to a social feed."),
    "pixel": ("像素遊戲", "Square 1:1 retro pixel art: genuine low-resolution 16-bit video game graphics, like a 256x256 image scaled up with "
                         "nearest-neighbor. Big chunky clearly visible square pixels, hard jagged stair-stepped edges, no anti-aliasing, no blur, "
                         "no smooth gradients: flat colors with dithering, a limited palette of about 32 colors. Small sprite characters only a "
                         "few dozen pixels tall with simple pixel faces, a tile-based background like a classic SNES RPG (no HUD, no UI)."),
    "storybook": ("水彩繪本", "Square 1:1 soft watercolor children's storybook illustration: gentle washes, visible paper texture, warm light, "
                              "rounded friendly characters, a cozy and whimsical mood."),
    "anime": ("日系動畫", "Square 1:1 Japanese anime key visual: clean cel shading, dynamic camera angle, expressive faces, dramatic lighting "
                          "and speed lines where there is action, vibrant colors."),
    "ink": ("水墨武俠", "Square 1:1 Chinese ink wash painting with a wuxia feel: flowing brush strokes, misty mountains and negative space, "
                        "muted ink tones with a few touches of color, figures in dynamic poses."),
    "ghibli": ("吉卜力風", "Square 1:1 hand-painted Japanese animated feature film still, in the style of classic Studio Ghibli movies: lush painted "
                           "backgrounds with rolling clouds and detailed nature, soft warm natural light, gentle cel-shaded characters with simple "
                           "expressive faces, a nostalgic, peaceful and whimsical mood even in the funny moment."),
    "herocomic": ("美式漫畫", "Square 1:1 classic American superhero comic book panel: heavy black inks, bold dynamic poses and foreshortening, "
                              "halftone dot shading, punchy primary colors, dramatic action lines and impact bursts (without any lettering)."),
    "clay": ("黏土動畫", "Square 1:1 stop-motion claymation still: characters and set sculpted from plasticine with visible fingerprints and "
                         "tool marks, slightly lumpy handmade shapes, miniature set lighting with soft shadows, big googly expressive eyes, cozy and goofy."),
    "impression": ("印象油畫", "Square 1:1 romantic impressionist oil painting: loose visible brushstrokes, shimmering dappled light on water and "
                               "sky, glowing sunset or moonlit clouds and stars, soft dreamy pastel and gold colors, figures small in a vast poetic "
                               "landscape, a tender and wistful mood."),
    "film": ("底片日常", "Square 1:1 quiet slice-of-life moment as if shot on 35mm film: soft natural light, gentle film grain, faded warm "
                         "muted colors, slightly washed-out highlights, a calm off-center composition with lots of empty space and small "
                         "everyday details, candid and unposed, calm and a little melancholic."),
    "press": ("新聞照片", "Square 1:1 on-the-spot news photograph, as if snapped by a press photographer who ran to the scene: harsh "
                          "on-camera flash or flat daylight, slightly tilted urgent framing, a little motion blur, bystanders reacting, "
                          "realistic gritty detail, the absurd moment treated with total seriousness."),
    "court": ("宮廷工筆", "Square 1:1 Chinese imperial court painting in fine gongbi style turned into a lively comedy scene: delicate ink outlines, "
                          "flat mineral colors of vermilion, jade green and gold on aged silk, palace halls, lanterns and ornate robes, figures with "
                          "exaggerated comic expressions and gestures in the middle of a mishap."),
    "soap": ("狗血劇照", "Square 1:1 still from an over-the-top melodramatic TV soap opera: extreme close-ups of shocked or tearful faces, "
                         "dramatic rim light and soft-focus glow, wind or rain blowing hair and cloaks, a pointing finger or a turned back "
                         "frozen mid-moment, saturated warm colors, cheesy and tense."),
}
# said again after the scene: the scene's words (a hundred or so) otherwise pull the picture back to a plain cartoon
LOCKS = {
    "comic": "a funny webcomic cartoon with bold outlines and exaggerated expressions",
    "chibi": "cute chibi sticker art with big heads and tiny bodies",
    "selfie": "a goofy wide-angle selfie with the main character's face big in the foreground",
    "painting": "a painterly, cinematic fantasy illustration",
    "pixel": "chunky low-resolution pixel art with big visible square pixels and no smooth shading, characters and background alike; "
             "not a painting, not a smooth cartoon, not 3D",
    "storybook": "a soft watercolor storybook painting with visible paper texture",
    "anime": "a cel-shaded Japanese anime key visual",
    "ink": "a Chinese ink wash painting with brush strokes and misty negative space",
    "ghibli": "a hand-painted Studio Ghibli film still with lush painted backgrounds and soft natural light",
    "herocomic": "an American superhero comic book panel with heavy inks and halftone dots",
    "clay": "a stop-motion claymation still, everything sculpted from plasticine",
    "impression": "a romantic impressionist oil painting with loose visible brushstrokes and glowing dreamy light",
    "film": "a candid 35mm film photograph with soft grain, faded muted colors and quiet empty space",
    "press": "a realistic on-the-spot press photograph with flash and urgent framing",
    "soap": "a melodramatic TV soap opera still with dramatic close-ups and soft-focus glow",
    "court": "a Chinese gongbi court painting on aged silk with fine ink outlines and flat vermilion, jade and gold colors",
}
# the looks that go with a way of telling, first the best: offered beside it, and what a random look is picked from
PAIRS = {
    "funny": ["comic", "chibi", "clay"], "brag": ["herocomic", "painting"], "chill": ["film", "chibi", "storybook"],
    "hotblood": ["anime", "herocomic"], "literary": ["film", "storybook", "impression"], "news": ["press"],
    "grumpy": ["comic", "clay"], "crescent": ["impression", "ghibli", "storybook"], "wuxia": ["ink"], "drama": ["soap"], "palace": ["court", "soap"],
    "stream": ["selfie", "pixel"],
}
RANDOM = "random"     # a character's style chosen anew for each post
NO_TEXT = (" The picture fills the whole square: no border, no frame, no panel edges. No text, no letters, no speech bubbles, no UI, no watermark,"
           " no labels, tags or signs with writing on anything. No blood, no gore, no severed heads or body parts.")
DEFAULTS = {"feed_characters": "[]", "feed_auto": "1", "feed_image_model": "nano-banana-2", "feed_tone": "funny", "feed_look": "comic",
            "feed_image_style": "", "feed_manual": "[]", "feed_off": "[]", "feed_styles": "{}", "feed_image_model_lite": "Nano-Banana-2-Lite"}
# feed_image_style: the owner's own words for the painter, instead of a look; feed_image_model_lite: the cheaper painter, for a
# simple scene (empty: every picture from feed_image_model); feed_manual: the characters whose posts
# are made only when their owner says so (text first as a draft, the picture when asked), not by the server's looks
CLASSES = {"DRUID": "德魯伊", "HUNTER": "獵人", "PALADIN": "聖騎士", "PRIEST": "牧師", "WARRIOR": "戰士", "MAGE": "法師",
           "ROGUE": "盜賊", "WARLOCK": "術士", "SHAMAN": "薩滿"}
FILE = re.compile(r"^[0-9a-f]{32}\.jpg$")
SYSTEM = "你替一個《魔獸世界》角色經營他自己的社群動態。照使用者給的資料寫。只回傳一個 JSON 物件，不要任何其他文字，也不要用程式碼框。"
RULES = """## 要做的事
上面是這個角色一段遊戲時間裡實際發生的事。替他寫一則貼文，回傳：
{{"caption": "貼文的文字", "tags": ["標籤", "標籤"], "image": "an English description of the picture", "complex": false, "hook": "給下一次的一句話", "angles": ["重點放在…", "重點放在…", "重點放在…"]}}
- `caption`：用這個角色自己的口吻（第一人稱「我」），像玩家發在 IG、Threads 的近況，繁體中文、臺灣用語、口語。
  60 到 150 個字，可以分兩段（用 \\n\\n）。不要用表情符號，不要用「——」。
- 語氣：{tone}
  語氣是這則貼文的靈魂，要一讀就認得出是這個風格，寧可過頭也不要寫得平淡；下面那些規則管的是事實和格式，不是要你收斂語氣。
- 這是社群貼文，不是戰報：不要寫幾點幾分；不要寫精確的數字（傷害、金額、擊殺數、幾分鐘），要講就用「十幾隻」「兩金多」
  「快一個小時」這種說法。等級、打了幾個首領、躺了幾次這種小數字可以寫。不要把隊友一個一個點名，提一兩個有戲的就好。
- 發生過的事不能改：地點、誰在場、贏或輸、升到幾級照資料；資料沒說的事不要當成發生過。誇飾和玩笑要一聽就知道是玩笑。
- 挑這一段最值得說的一兩件事寫，不要把資料從頭念一遍，也不要照行程一站一站交代（先去哪、再去哪、最後去哪），除非「玩家自己補充」要的就是這個。資料裡說「另有一則貼文」的事，一句帶過或不提。
- 「連續劇」那一段有線索、或上一則留了話，而這次的事接得上，最多接一句，放在中間或結尾（「又」「這次終於」）；接不上就完全不要提。
  開頭直接講這次的事：不要用「上次說…結果…」「說好的…」開頭。
- 「之前的貼文」是寫過的：開頭的方式、梗、比喻、句型都要跟它們不一樣，不要沿用同一個自嘲（例如每則都說自己是沙包）。
- 隊友用名字或職業稱呼，不要猜性別（不要用「她」「他」）。
- 「玩家自己補充」那一段是當事人自己說的，優先於上面和下面所有挑重點、寫法的規則：
  它說的事是真相，一定要寫進去，跟資料的推測不合時以它為準；它說要把重點放在什麼、要怎麼寫（例如重點放在一路跑、
  要把去過的地方都講出來、一直在做某件事），整則就照它寫，把它講的那件事當成主軸寫滿，資料裡的其他事（任務、掉寶、隊友）
  最多一句帶過或不提；「不要照行程交代」「只挑一兩件事」這類規則在它要求的時候不算數。語氣照樣要用上面的風格。
- `hook`：這個角色對下一次的一句預告、嘴硬或立旗（二十個字以內，要提到這則裡的一個地方、怪或隊友），句型不要跟「用過的結尾」一樣；
  沒有好的就給空字串。
- `angles`：三個換個重點重寫的方向，給玩家挑來當補充用。每個一句話（三十個字以內），用「重點放在」開頭，
  各抓這段資料裡另一件值得寫的事（另一個任務、一場首領戰、一個地方、一個隊友、一次陣亡、一段飛行），
  三個彼此不一樣，也不要跟這則 caption 的重點一樣；只能用資料裡有的事，不要編。
- `tags`：3 到 5 個，不要加 #，每個八個字以內，可以有一個是梗。
- `image`：一張圖的英文描述，50 到 100 個英文字。畫這一段裡最好笑、最糗或最誇張的一刻，要有一個一眼看得懂的笑點
  （誇張的表情、懸殊的體型、倒楣的瞬間、荒謬的對比），不要畫成正經的宣傳圖或全員合照。寫清楚：在哪裡、主角在做什麼、
  笑點是什麼、身邊有誰（最多兩三個）。主角的種族和職業照資料；德魯伊戰鬥時是熊或豹的形態。
  不要寫畫風，不要要求任何文字或對話框出現在圖裡，不要寫角色或玩家的名字。
  不要畫血、傷口、斷肢或砍下的頭：任務要的頭顱、屍體這類東西，畫成綁起來的布袋、包裹或戰利品袋。
  不要用會被畫成招牌、標籤、字條的字眼（courier、delivery、label、sign、note、poster、FRAGILE 這類），也不要讓東西上寫著字。
- `complex`：這張圖難不難畫。三個以上要看得清楚的角色、混亂的群戰、細節很多的場景、或笑點要靠細微的動作和表情才看得懂：true；
  一兩個角色、一個簡單的動作或對比：false。
"""


class SettingsIn(BaseModel):
    characters: Optional[List[str]] = Field(None, max_length=50, description="the characters told, by id")
    auto: Optional[bool] = None
    image_model: Optional[str] = Field(None, min_length=1, max_length=120)
    image_model_lite: Optional[str] = Field(None, max_length=120, description="the cheaper painter, for a simple scene; empty: none")
    tone: Optional[str] = Field(None, description="how the words are written: a key of TONES")
    look: Optional[str] = Field(None, description="how the pictures look: a key of LOOKS")
    image_style: Optional[str] = Field(None, max_length=600, description="the owner's own words for the painter; empty: the look's")


class PageIn(BaseModel):
    open: Optional[bool] = None
    characters: Optional[List[str]] = Field(None, max_length=200, description="the characters it shows")
    every: bool = Field(False, description="every character, also those to come")
    renew: bool = Field(False, description="a new link; the old one stops working")


class BuffIn(BaseModel):
    buff: str


class NoteIn(BaseModel):
    text: str = Field(max_length=300)


class DraftWriteIn(NoteIn):
    tone: Optional[str] = Field(None, max_length=20)     # a key of TONES, or random; left out: its character's


class DraftLookIn(BaseModel):
    look: Optional[str] = Field(None, max_length=20)     # a key of LOOKS, or random; empty: its character's


class RestyleIn(BaseModel):
    tone: Optional[str] = Field(None, max_length=20)     # a key of TONES, or random; empty: the words kept
    look: Optional[str] = Field(None, max_length=20)     # a key of LOOKS, or random; empty: the picture kept


class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=200)


COMMENTS_EACH = 30                                   # one person's comments on one post, at most


class CaptionIn(BaseModel):
    caption: str = Field(min_length=1, max_length=1200)
    tags: Optional[List[str]] = Field(None, max_length=5)     # left out: unchanged


SHOTS_MAX, SHOTS_NEAR = 6, 12          # screenshots with a post at most; offered besides those taken while it was played
SHOTS_AROUND = timedelta(hours=2)      # how long before or after the play a screenshot is still offered with it (a dungeon's way there and back)


SHOT_FRAME = re.compile(r"^(none|light|dark|polaroid|poem|film|news|wuxia|hotblood|drama|chill|grumpy|brag|postcard|quest|wanted|manga|"
                        r"magazine|pixel|movie|weather|passport|gfx|vhs|camera|diary|card)(:[0-9]{1,4})?$")


class ShotsIn(BaseModel):
    shots: List[str] = Field(default_factory=list, max_length=SHOTS_MAX)
    frames: Optional[Dict[str, str]] = None      # a screenshot's frame (shotinfo.js), drawn over it where the post is shown; left out: unchanged

    @field_validator("frames")
    @classmethod
    def _frames(cls, v):
        if v is not None and (len(v) > 12 or any(not SHOT_FRAME.match(f or "") for f in v.values())):
            raise ValueError("bad frame")
        return v


class StyleIn(BaseModel):
    character_id: str
    tone: Optional[str] = Field(None, max_length=20)     # left out: unchanged; empty: the site's
    look: Optional[str] = Field(None, max_length=20)


class ModeIn(BaseModel):
    character_id: str
    mode: str = Field(pattern="^(auto|manual|off)$")


class MakeIn(BaseModel):
    character_id: str
    playing: bool = False             # also the stretch still being played (by hand: "I stop here")


def _at(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _z(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def coins(copper: int) -> str:
    """Money as the game says it: 23612 -> 2 金 36 銀."""
    n = abs(int(copper))
    g, s, c = n // 10000, n // 100 % 100, n % 100
    return " ".join(x for x in (f"{g} 金" if g else "", f"{s} 銀" if s else "", f"{c} 銅" if c and not g else "") if x) or "0"


TRACK = 160             # how many points of a post's way are drawn at most
SPILL = 4               # how many posts a page of the feed may run over its limit, so as not to end inside a night
SPENT = {"trainer": "找訓練師學技能", "flight": "飛行費", "repair": "修裝備", "buy": "跟商人買東西", "mail": "寄信",
         "auction": "拍賣場", "quest": "任務", "trade": "交易"}


def rough(copper: int) -> str:
    """Money the way it is said in passing: 23612 -> 兩金多, 7146 -> 七十幾銀, 500 -> 幾銀."""
    n = abs(int(copper))
    digit = "零一兩三四五六七八九"
    if n >= 100000:
        return f"{n // 10000} 金左右"
    if n >= 10000:
        return f"{digit[n // 10000]}金多" if n % 10000 >= 1500 else f"{digit[n // 10000]}金"
    if n >= 1000:
        return "十幾銀" if n < 2000 else f"{'零一二三四五六七八九'[n // 1000]}十幾銀"
    return "幾銀" if n >= 100 else "幾個銅板"


def about(n: int) -> str:
    """A count the way it is said in passing: 192 -> 快兩百, 42 -> 四十幾."""
    digit = "零一兩三四五六七八九"
    if n < 10:
        return str(n)
    if n < 20:
        return "十幾"
    if n < 100:
        tens = "零一二三四五六七八九"[n // 10]            # 二十幾, not 兩十幾
        return f"{tens}十幾" if n % 10 else f"{tens}十"
    if n < 1000:
        h, r = divmod(n, 100)
        return f"快{digit[h + 1] if h < 9 else '一千'}{'百' if h < 9 else ''}" if r >= 80 else f"{digit[h]}百{'多' if r >= 10 else ''}"
    return f"{n // 1000} 千多"


def lasted(minutes: int) -> str:
    """A length of play the way it is said in passing: 212 -> 三個半小時."""
    if minutes < 50:
        return "半小時左右" if minutes >= 20 else "一下子"
    half = round(minutes / 30)
    hours = half // 2
    return f"{'零一兩三四五六七八九'[hours] if hours < 10 else hours}個{'半' if half % 2 else ''}小時"


def awards(f: Dict[str, Any], me: str, kind: str = "diary") -> List[Dict[str, str]]:
    """The titles a stretch hands out, for the page to show instead of numbers: [{title, who}], at most four.
    A level's post hands out only its own."""
    out: List[Dict[str, str]] = []
    if kind == "level":
        return [{"title": f"連升 {len(f['levels'])} 級", "who": me}] if len(f.get("levels") or []) >= 2 else []
    total: Dict[str, Counter] = {"damage": Counter(), "taken": Counter(), "healing": Counter()}
    for x in f.get("fights") or []:
        for k in total:
            total[k].update(x.get(k) or {})
    dmg = total["damage"].most_common()
    if len(dmg) >= 2:
        out.append({"title": "火力擔當", "who": dmg[0][0]})
        if total["taken"]:
            out.append({"title": "人肉沙包", "who": total["taken"].most_common(1)[0][0]})
        if total["healing"]:
            out.append({"title": "救命恩人", "who": total["healing"].most_common(1)[0][0]})
        if len(dmg) >= 3 and dmg[-1][0] == me and out[0]["who"] != me:
            out.append({"title": "傷害墊底", "who": me})
    if len(f.get("levels") or []) >= 2:
        out.append({"title": f"連升 {len(f['levels'])} 級", "who": me})
    if len(f.get("deaths") or []) >= 2:
        out.append({"title": "地板常客", "who": me})
    if (f.get("top_kills") or []) and f["top_kills"][0][1] >= 8:
        out.append({"title": "今晚的苦主", "who": f["top_kills"][0][0]})
    if abs(f.get("money") or 0) >= 10000:
        out.append({"title": "荷包大失血" if f["money"] < 0 else "發了一筆", "who": me})
    if sum((f.get("travel") or {}).get(k, 0) for k in ("walk", "swim", "ghost")) >= TREK_YARDS:
        out.append({"title": "飛毛腿", "who": me})
    return out[:4]


def threads(before: List[Dict[str, Any]], f: Dict[str, Any], kind: str = "diary") -> List[str]:
    """What runs on from the character's earlier diaries into this stretch, said in a few words each.
    `before`: the facts of those diaries, the latest first."""
    out: List[str] = []

    def run(test: Callable[[Dict[str, Any]], bool]) -> int:
        n = 0
        for g in before:
            if not test(g):
                break
            n += 1
        return n
    for d in f.get("dungeons") or []:
        times = sum(1 for g in before for x in g.get("dungeons") or [] if x.get("name") == d["name"])
        if times:
            out.append(f"第 {times + 1} 次進{d['name']}")
    lost = {x["name"] for g in before for x in g.get("fights") or [] if not x.get("won")}
    won = {x["name"] for g in before for x in g.get("fights") or [] if x.get("won")}
    for name in dict.fromkeys(x["name"] for x in f.get("fights") or [] if x.get("won")):
        if name in lost and name not in won:
            out.append(f"之前輸給{name}，這次打倒了")
    if kind != "diary":
        return out[:3]
    here = [x.get("zone") for x in f.get("deaths") or []]
    if here:
        n = run(lambda g: bool(g.get("deaths")))
        if n:
            out.append(f"連續 {n + 1} 段都有陣亡")
        again = next((z for z in here if z and before and z in [x.get("zone") for x in before[0].get("deaths") or []]), None)
        if again:
            out.append(f"上一段也在{again}躺過")
    elif before and before[0].get("deaths"):
        out.append(f"上一段躺了 {len(before[0]['deaths'])} 次，這次一次都沒死")
    for m in f.get("party") or []:
        n = run(lambda g: m["name"] in [x.get("name") for x in g.get("party") or []])
        if n >= 2:
            out.append(f"和{m['name']}連續 {n + 1} 段同隊")
            break
    zone = (f.get("main_zones") or [None])[0]
    n = run(lambda g: bool(zone) and (g.get("main_zones") or [None])[0] == zone)
    if n >= 1:
        out.append(f"連續 {n + 1} 段都泡在{zone}")
    top = (f.get("top_kills") or [[None]])[0][0]
    if top and before and (before[0].get("top_kills") or [[None]])[0][0] == top:
        out.append(f"跟上一段一樣，打最多的又是{top}")
    return out[:5]


def stretches(events: List[Tuple[datetime, str, Dict[str, Any]]], gap: int = GAP) -> List[List[Tuple[datetime, str, Dict[str, Any]]]]:
    """The events (in order of time) cut where nothing was played for `gap` seconds. What is not play
    (IDLE) neither starts nor continues a stretch, but stays in the one it falls in."""
    out: List[List[Tuple[datetime, str, Dict[str, Any]]]] = []
    last: Optional[datetime] = None
    for e in events:
        played = e[1] not in IDLE
        if last is None or (e[0] - last).total_seconds() > gap:
            if not played:
                continue
            out.append([])
        out[-1].append(e)
        if played:
            last = e[0]
    return out


def runs(part: List[Tuple[datetime, str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """The dungeon visits of a stretch in which a boss was fought: [{name, start, end, bosses}], visits to
    the same dungeon one after another as one (a reset, a walk back in after a wipe)."""
    out: List[Dict[str, Any]] = []
    now: Optional[Dict[str, Any]] = None

    def close(t: datetime) -> None:
        nonlocal now
        if now and now["bosses"]:
            now["end"] = t
            if out and out[-1]["name"] == now["name"]:
                out[-1]["end"], out[-1]["bosses"], out[-1]["times"] = t, out[-1]["bosses"] + now["bosses"], out[-1]["times"] + 1
            else:
                out.append(now)
        now = None
    for t, kind, p in part:
        if kind == "INSTANCE_ENTERED":
            close(t)
            now = {"name": p.get("name") or "副本", "start": t, "end": t, "bosses": 0, "times": 1}
        elif kind == "GROUP_ENCOUNTER" and now:
            now["bosses"] += 1
        elif kind == "INSTANCE_LEFT":
            close(t)
    if part:
        close(part[-1][0])
    return out


FALLS = {"摔落": "摔死", "火焰": "被火燒死", "溺水": "淹死", "岩漿": "掉進岩漿", "疲勞": "游太遠累死"}


def killed_by(part: List[Tuple[datetime, str, Dict[str, Any]]], t: datetime) -> Dict[str, Any]:
    """Who or what a death came from: the meter of the hits taken around it (it is written once a minute, so the
    first one after the death, or one just before), the one who hit hardest and the next; `how` when it was the
    world itself (a fall, fire). Without a meter, the enemy that was on the character then. {} when not known."""
    near = [(u, q["hurt"]) for u, k, q in part if k == "GROUP_METER" and isinstance(q.get("hurt"), dict) and q["hurt"]
            and -30 <= (u - t).total_seconds() <= 60]
    if near:
        hurt = min(near, key=lambda x: ((x[0] < t), abs((x[0] - t).total_seconds())))[1]
        by: Counter = Counter()
        for key, n in hurt.items():
            if isinstance(n, (int, float)):
                by[key.partition("｜")[0]] += n
        top = [n for n, _ in by.most_common(2) if n]
        if top and top[0] == "環境":
            what = max(((k, n) for k, n in hurt.items() if k.startswith("環境｜") and isinstance(n, (int, float))), key=lambda x: x[1])[0]
            return {"how": FALLS.get(what.partition("｜")[2], what.partition("｜")[2] or "環境傷害")}
        if top:
            return {"by": [n for n in top if n != "環境"][:2]}
    mob = next((q.get("mob_name") for u, k, q in part if k == "THREAT" and q.get("mob_name") and abs((u - t).total_seconds()) <= 10), None)
    return {"by": [mob]} if mob else {}


# 走了多遠: each map's size in yards (across, down), from the game's own MAP_RECT events; kept up to date by sizes()
MAP_SIZES: Dict[int, Tuple[float, float]] = {}
# walk_fast: the part of walk gone faster than running; of it (addon 0.4.19) walk_travel in 旅行形態 or 幽魂之狼,
# walk_cat in 獵豹形態, walk_dash under a speed buff (疾奔, 疾跑, 獵豹守護): parts, which may overlap, never added to walk
TRAVEL_KINDS = ("walk", "mount", "swim", "ghost", "taxi", "walk_fast", "walk_travel", "walk_cat", "walk_dash")
TREK_YARDS = 22000            # on foot this far (about 20 km) in a stretch: 飛毛腿, and the page's 長途跋涉
FAST_YARDS = 17               # yards a second past which a way between two samples is a flight (a bird goes ~30)


def km(yards: float) -> str:
    """Yards as kilometres, one decimal: 27340 -> '25.0'."""
    return f"{yards * 0.9144 / 1000:.1f}"


def sizes(conn) -> None:
    """Read the maps' sizes (yards) from the MAP_RECT events the addon sends once a map."""
    for r in conn.execute("SELECT payload_json FROM events WHERE event_type='MAP_RECT'"):
        try:
            p = json.loads(r[0])
            w, h = abs(float(p["world_y1"]) - float(p["world_y0"])), abs(float(p["world_x1"]) - float(p["world_x0"]))
            if w > 0 and h > 0:
                MAP_SIZES[int(p["map_id"])] = (w, h)
        except (ValueError, KeyError, TypeError):
            continue


def travel(part: List[Tuple[datetime, str, Dict[str, Any]]]) -> Dict[str, int]:
    """How far the character went in these events, in yards, by how: walk, mount, swim, ghost (running back to the
    body), taxi (flight paths); and walk_fast, the part of walk gone clearly faster than running (a cat or travel
    form, a ghost wolf: addon 0.4.10), counted in walk too, never added to it. The addon from 0.4.9 counts it itself twice a second and sends it with each position
    sample (`moved`); before that it is reckoned here from one sample to the next (a straight line, so a winding way
    comes out shorter), with a flight told by speed and a jump (a hearthstone, a portal) left out."""
    out: Counter = Counter()
    prev: Optional[Tuple[datetime, Dict[str, Any]]] = None
    flying = False
    for t, kind, p in part:
        if kind in ("FLIGHT_STARTED", "FLIGHT_ENDED"):
            flying, prev = kind == "FLIGHT_STARTED", None
            continue
        if kind != "LOCATION_SAMPLE":
            continue
        moved = p.get("moved")
        if isinstance(moved, dict):
            for how, yards in moved.items():
                if how in TRAVEL_KINDS and isinstance(yards, (int, float)) and 0 < yards < 100000:
                    out[how] += yards
        elif prev and prev[1].get("map_id") == p.get("map_id") and p.get("map_id") in MAP_SIZES:
            a, size = prev[1], MAP_SIZES[p["map_id"]]
            try:
                d = math.hypot((p["x"] - a["x"]) / 100 * size[0], (p["y"] - a["y"]) / 100 * size[1])
            except (KeyError, TypeError):
                d = 0.0
            fast = d / max((t - prev[0]).total_seconds(), 1) > FAST_YARDS
            if flying or (fast and d <= 150):
                out["taxi"] += d
            elif not fast:
                out["swim" if a.get("swimming") else "mount" if a.get("mounted") else "walk"] += d
        prev = (t, p)
    return {k: round(v) for k, v in out.items() if v >= 1}


def facts(part: List[Tuple[datetime, str, Dict[str, Any]]], who: Dict[str, Any]) -> Dict[str, Any]:
    """What happened in these events, counted: the numbers a post shows and a writer is told."""
    me = who.get("name") or "我"
    kills: Counter = Counter()
    zones: Counter = Counter()
    order: List[str] = []
    f: Dict[str, Any] = {"started_at": _z(part[0][0]), "ended_at": _z(part[-1][0]), "levels": [], "quests": [], "deaths": [],
                         "fights": [], "dungeons": [], "party": [], "loot": [], "trades": [], "achievements": [], "weather": None}
    money: List[int] = []
    party: Dict[str, Dict[str, Any]] = {}
    skies: List[Tuple[Optional[str], str]] = []
    level, flying = None, False
    done: List[Tuple[datetime, str]] = []          # quests handed in, when: what is got in the same moment is their reward
    took_off: Optional[str] = None
    goals: Dict[str, Dict[str, Dict[str, Any]]] = {}       # what was done for each quest: its goals, as far as they got
    pushed: Counter = Counter()                           # how many times each quest moved on
    last_kill: Optional[Tuple[datetime, str]] = None
    flights: List[Dict[str, str]] = []
    spent: Dict[str, Dict[str, Any]] = {}         # where the money went: by what for, and where most of it
    learned: List[str] = []
    story: List[str] = []                # the turns of the stretch in the order they came
    here: Optional[str] = None           # where the character is, and the dungeon it is inside
    inside: Optional[str] = None
    for t, kind, p in part:
        zone = p.get("zone_name")
        here = zone or here
        if kind == "INSTANCE_ENTERED":
            inside = p.get("name") or "副本"
            if f"進{inside}" not in story[-1:]:
                story.append(f"進{inside}")
        elif kind == "INSTANCE_LEFT":
            inside = None
        if kind in ("FLIGHT_STARTED", "FLIGHT_ENDED"):
            flying = kind == "FLIGHT_STARTED"
            if flying:
                took_off = zone or here
            elif took_off and zone and zone != took_off:
                flights.append({"from": took_off, "to": zone})
        # where the stretch was spent: something done there counts for more than standing there, flown over for nothing
        if zone and (kind in ("MOB_KILLED", "QUEST_COMPLETED", "PLAYER_DIED") or (kind == "LOCATION_SAMPLE" and not flying)):
            zones[zone] += 1 if kind == "LOCATION_SAMPLE" else 3
            if zone not in order:
                order.append(zone)
        if kind == "MOB_KILLED":
            kills[p.get("monster_name") or ""] += 1
            last_kill = (t, p.get("monster_name") or "")
            level = level or p.get("player_level")
        elif kind == "LEVEL_UP" and p.get("level"):
            by = next((f"剛交了任務「{q['quest_name']}」" if k == "QUEST_COMPLETED" else f"剛打倒{q.get('monster_name') or '一隻怪'}"
                       for u, k, q in reversed(part) if k in ("QUEST_COMPLETED", "MOB_KILLED") and 0 <= (t - u).total_seconds() <= 90
                       and (k == "MOB_KILLED" or q.get("quest_name"))), None)
            f["levels"].append({"level": p["level"], "at": _z(t), "where": inside or here, "by": by})
            story.append(f"升到 {p['level']} 級")
        elif kind == "QUEST_COMPLETED" and p.get("quest_name"):
            f["quests"].append(p["quest_name"])
            done.append((t, p["quest_name"]))
        elif kind == "QUEST_PROGRESS" and p.get("quest_name"):
            pushed[p["quest_name"]] += 1
            goal = re.sub(r"^\s*\d+\s*/\s*\d+\s*", "", str(p.get("objective") or "")).strip()
            if goal:
                g = goals.setdefault(p["quest_name"], {}).setdefault(goal, {"goal": goal})
                g.update({k: p[k] for k in ("have", "need") if isinstance(p.get(k), int)})
                # a named one felled right before: what was got was taken from it (蘭恩·血牙 for 蘭恩·血牙的顱骨)
                if last_kill and last_kill[1] and goal.startswith(last_kill[1]) and goal != last_kill[1] and 0 <= (t - last_kill[0]).total_seconds() <= 10:
                    g["from"] = last_kill[1]
        elif kind == "PLAYER_DIED":
            f["deaths"].append({"at": _z(t), "zone": zone})
            story.append(f"在{inside or zone or '路上'}陣亡")
        elif kind == "MONEY_CHANGED" and isinstance(p.get("total"), int):
            if not money:
                money.append(p["total"] - (p.get("delta") or 0))        # what there was before the first change
            money.append(p["total"])
            d = p.get("delta")
            if isinstance(d, int) and d < 0:
                why = SPENT.get(p.get("reason") or "", "其他")
                x = spent.setdefault(why, {"for": why, "copper": 0, "times": 0, "where": Counter()})
                x["copper"] -= d
                x["times"] += 1
                x["where"][inside or zone or here or ""] -= d
                if why == "找訓練師學技能" and f"在{zone or here or '城裡'}找訓練師學技能" not in story:
                    story.append(f"在{zone or here or '城裡'}找訓練師學技能")
        elif kind == "SPELL_LEARNED" and (p.get("name") or p.get("spell_name")):
            n = p.get("name") or p.get("spell_name")
            learned.append(f"{n}（{p['rank']}）" if p.get("rank") else n)
        elif kind == "GROUP_ENCOUNTER" and p.get("name"):
            def named(d: Any) -> Dict[str, int]:
                return {(k or me): int(v) for k, v in (d or {}).items() if isinstance(v, (int, float))}
            f["fights"].append({"name": p["name"], "won": bool(p.get("success")), "seconds": p.get("duration"), "at": _z(t),
                                "damage": named(p.get("damage")), "healing": named(p.get("healing")), "taken": named(p.get("taken"))})
        elif kind in ("GROUP_JOINED", "GROUP_MEMBER_JOINED"):
            for m in (p.get("members") or [p]):
                if m.get("name"):
                    old = party.get(m["name"], {})
                    party[m["name"]] = {"name": m["name"], "class": m.get("class") or old.get("class"), "level": m.get("level") or old.get("level")}
        elif kind == "ITEM_LOOTED" and p.get("item_name") and ((p.get("quality") or 0) >= 2 or (p.get("sell_price") or 0) >= 1000):
            got = {"name": p["item_name"], "price": p.get("sell_price") or 0, "quality": p.get("quality"), "at": t}
            f["loot"].append(got)
        elif kind == "TRADE_COMPLETED" and p.get("with"):
            got = [i.get("name") for i in (p.get("got") or {}).get("items") or [] if i.get("name")]
            gave = [i.get("name") for i in (p.get("gave") or {}).get("items") or [] if i.get("name")]
            f["trades"].append({"with": p["with"], "got": got, "gave": gave})
        elif kind == "ACHIEVEMENT_EARNED" and p.get("name"):
            f["achievements"].append(p["name"])
        elif kind == "WEATHER_CHANGED" and p.get("weather") and p["weather"] != "clear" and not flying:
            skies.append((zone, p["weather"]))
    for d in f["deaths"]:
        d.update(killed_by(part, _at(d["at"])))
    for x in f["loot"]:                      # a reward of a quest handed in that moment, not something picked up
        t = x.pop("at")
        q = next((n for u, n in done if abs((u - t).total_seconds()) <= 3), None)
        if q:
            x["for"] = q
    f["flights"] = flights[:4]
    f["spent"] = [{"for": x["for"], "copper": x["copper"], "times": x["times"],
                   "where": next((w for w, _ in x["where"].most_common(1) if w), None)}
                  for x in sorted(spent.values(), key=lambda x: -x["copper"])]
    f["learned"] = learned[:8]
    # the quest the stretch was spent on most: handed in (a chain, again and again) and pushed on
    worked = Counter({q: 2 * n for q, n in Counter(f["quests"]).items()})
    worked.update(pushed)
    best = next((q for q, n in worked.most_common(1) if n >= 3), None)
    if best:
        f["main_quest"] = {"name": best, "times": f["quests"].count(best), "goals": list(goals.get(best, {}).values())[:4],
                           "rewards": [x["name"] for x in f["loot"] if x.get("for") == best][:3]}
    seen = {x["name"]: x for x in sorted(f["loot"], key=lambda x: x["price"])}          # one of each, the dearest first
    f["loot"] = sorted(seen.values(), key=lambda x: -x["price"])[:6]
    f["dungeons"] = [{"name": r["name"], "bosses": r["bosses"], "times": r["times"],
                      "minutes": round((r["end"] - r["start"]).total_seconds() / 60)} for r in runs(part)]
    f["minutes"] = round((part[-1][0] - part[0][0]).total_seconds() / 60)
    f["story"] = story[:14]
    f["kills"], f["top_kills"] = sum(kills.values()), [[n, c] for n, c in kills.most_common(6) if n][:5]
    f["zones"] = [z for z in order if zones[z] >= 3][:8] or order[:3]
    f["main_zones"] = [z for z, _ in zones.most_common(2)]
    f["weather"] = next((w for z, w in skies if z is None or z in f["zones"]), None)       # the weather where it was played
    f["travel"] = travel(part)
    f["money"] = money[-1] - money[0] if len(money) > 1 else 0
    f["party"] = list(party.values())[:9]
    up = [x["level"] for x in f["levels"]]
    f["level_to"] = max(up) if up else (level or who.get("level"))
    f["level_from"] = min(up) - 1 if up else f["level_to"]
    return f


def company(part: List[Tuple[datetime, str, Dict[str, Any]]], a: datetime, b: datetime) -> set:
    """The names of the party's members who were in it at some time between `a` and `b`."""
    came: Dict[str, datetime] = {}
    there: set = set()
    for t, kind, p in part:
        if t > b:
            break
        if kind in ("GROUP_JOINED", "GROUP_MEMBER_JOINED"):
            for m in (p.get("members") or [p]):
                if m.get("name"):
                    came.setdefault(m["name"], t)
        elif kind == "GROUP_MEMBER_LEFT" and p.get("name") in came:
            if t >= a:
                there.add(p["name"])
            del came[p["name"]]
        elif kind == "GROUP_LEFT":
            if t >= a:
                there |= set(came)
            came.clear()
    return there | set(came)


def worth(f: Dict[str, Any]) -> bool:
    """Whether a stretch has anything to tell."""
    return bool(f["levels"] or f["fights"] or f["achievements"] or len(f["quests"]) >= 2 or f["kills"] >= 10)


def planned(part: List[Tuple[datetime, str, Dict[str, Any]]], who: Dict[str, Any], quiet_ok: bool = False) -> List[Dict[str, Any]]:
    """The posts a finished stretch gives: [{kind, started_at, ended_at, title, facts}], its diary first; none
    for a stretch with nothing to tell, unless `quiet_ok` (nothing was posted for long) and it lasted QUIET
    minutes: then its diary, told as a quiet one."""
    f = facts(part, who)
    if not worth(f):
        if not quiet_ok or (part[-1][0] - part[0][0]).total_seconds() < QUIET * 60:
            return []
        f["quiet"] = True
    visits = runs(part)
    for d, r in zip(f["dungeons"], visits):            # who of the stretch's company was inside
        d["with"] = sorted(company(part, r["start"], r["end"]))
    out = [{"kind": "diary", "started_at": f["started_at"], "ended_at": f["ended_at"], "title": "、".join(f["main_zones"]) or "冒險", "facts": f}]
    if (part[-1][0] - part[0][0]).total_seconds() < LONG:
        return out
    inside_any = lambda t: any(r["start"] <= t <= r["end"] for r in visits)
    outside = [e for e in part if not inside_any(e[0])]
    if visits and outside:
        # a dungeon told in a post of its own is not told again in the diary: the diary is what was done outside it
        # (before and after), over the whole stretch's time; the dungeon is one line pointing to its post
        d = facts(outside, who)
        d.update({k: f[k] for k in ("started_at", "ended_at", "minutes", "level_from", "level_to", "levels", "party", "weather")})
        d["dungeons"] = []
        out[0]["facts"] = d
        out[0]["title"] = "、".join(d["main_zones"] or f["main_zones"]) or "冒險"
    for r in visits:
        inside = [e for e in part if r["start"] <= e[0] <= r["end"]]
        before = [x["level"] for x in f["levels"] if _at(x["at"]) < r["start"]]
        g = facts(inside, {**who, "level": max(before) if before else f["level_from"]})
        there = company(part, r["start"], r["end"])     # they joined before the door, so the visit itself does not name them
        g["party"] = [m for m in f["party"] if m["name"] in there]
        out.append({"kind": "dungeon", "started_at": _z(r["start"]), "ended_at": _z(r["end"]), "title": r["name"], "facts": g})
    if f["levels"]:
        # the level's own post is about the moments it came at, not the whole stretch again
        ups = [_at(x["at"]) for x in f["levels"]]
        # not what was done in a dungeon told on its own, unless the level came inside it
        near = [e for e in part if any(u - timedelta(minutes=20) <= e[0] <= u for u in ups)
                and not any(r["start"] <= e[0] <= r["end"] and not any(r["start"] <= u <= r["end"] for u in ups) for r in visits)]
        g = facts(near, who)
        there = set().union(*(company(part, u - timedelta(minutes=20), u) for u in ups))
        g["party"], g["minutes"], g["dungeons"] = [m for m in f["party"] if m["name"] in there], f["minutes"], []
        g["levels"] = f["levels"]                       # where and by what each came is known from the whole stretch
        out.append({"kind": "level", "started_at": f["levels"][0]["at"], "ended_at": f["levels"][-1]["at"],
                    "title": f"升到 {f['level_to']} 級", "facts": g})
    out[0]["facts"]["also"] = [f"{KINDS[p['kind']]}（{p['title']}）" for p in out[1:]]
    return out


def brief(post: Dict[str, Any], who: Dict[str, Any], tone: str = "funny", tz: float = 8) -> str:
    """What the writer of a post is told: who the character is and what happened, as text. Said the way a
    post says things: the order of what happened, not its clock; roughly how much, not the figure."""
    f, me = post["facts"], who.get("name") or "我"
    start = _at(f["started_at"]) + timedelta(hours=tz)
    hour = start.hour
    time_of_day = "半夜" if hour < 5 else "早上" if hour < 12 else "下午" if hour < 18 else "晚上"

    def order(d: Dict[str, int]) -> List[str]:
        return [n for n, _ in sorted(d.items(), key=lambda x: -x[1])]
    kin = who.get("kin") or []
    if kin:                                  # the player's other characters: one person, each character its own story
        main = max([{"name": me, "level": f["level_to"], "me": True}, *kin], key=lambda k: k.get("level") or 0)
        others = "、".join(f"{k['name']}（{k.get('level') or '?'} 級{CLASSES.get(k.get('class') or '', '')}）" for k in kin)
        kin_line = (f"\n同一個玩家的其他角色：{others}。" + ("這隻是主角色。" if main.get("me") else f"主角色是{main['name']}，這隻是小號。")
                    + "偶爾可以順口提到（例如換小號上來透氣、本尊最近在忙什麼），但不要每篇都講；那些角色的事不是這隻做的，不要寫成這隻的經歷。")
    else:
        kin_line = ""
    lines = [f"## 角色\n{me}，{who.get('race') or ''} {CLASSES.get(who.get('class') or '', who.get('class') or '')}，這時候 {f['level_to']} 級。" + kin_line,
             f"## 這則貼文\n種類：{KINDS[post['kind']]}（{post['title']}）。"
             + {"diary": "寫這一整段遊戲時間。", "dungeon": "只寫這個副本裡的事。",
                "level": f"主題是升級：從 {f['level_from']} 級到 {f['level_to']} 級。只寫升級前後那一下：在哪裡、做了什麼就升了、當下的感覺。"
                         "這一晚其他的事另有日記，不要重講。"}[post["kind"]],
             f"## 發生的事（{time_of_day}，{'整段玩了' if post['kind'] != 'level' else '這一晚玩了'}{lasted(f['minutes'])}）"]
    if f.get("quiet"):
        lines.append("這一段沒什麼大事，只是上線小玩一下：就寫這種平淡的小事（晃了哪裡、做了什麼小事），不要硬講成大事件。")
    if f.get("also"):
        lines.append("這一段另有一則貼文專門講：" + "、".join(f["also"]) + "，跟這則同時發出。這裡最多一句帶過，"
                     "用這次的副本名或等級、自己的話說（例如「中間去了一趟〇〇」，〇〇換成這次的），也可以完全不提；"
                     "不要寫那裡面的首領或過程，不要寫「晚點、之後、另開一篇、下篇再說」這類預告。")
    if f["zones"]:
        lines.append("待過的地方（照順序）：" + " → ".join(f["zones"][:6]))
    if f["weather"]:
        lines.append(f"天氣：{ {'rain': '下雨', 'snow': '下雪', 'storm': '沙暴'}.get(f['weather'], f['weather']) }")
    if f["party"]:
        lines.append(("這一段裡先後同隊過的人（不一定同時在）：" if post["kind"] == "diary" else "一起的隊友：")
                     + "、".join(f"{m['name']}（{m.get('level') or '?'} 級{CLASSES.get(m.get('class') or '', '')}）" for m in f["party"]))
    for d in f["dungeons"]:
        lines.append(f"副本：{d['name']}，進去 {d['times']} 趟，打了 {d['bosses']} 場首領戰，{lasted(d['minutes'])}"
                     + (f"；在裡面的隊友：{'、'.join(d['with'])}" if d.get("with") else ""))
    if f["fights"]:
        won = sum(1 for x in f["fights"] if x["won"])
        names = list(dict.fromkeys(x["name"] for x in f["fights"]))
        lines.append(f"首領戰 {len(f['fights'])} 場，贏 {won} 場" + (f"、輸 {len(f['fights']) - won} 場" if won < len(f["fights"]) else "")
                     + "：" + "、".join(names[:8]))
        total: Dict[str, Counter] = {"damage": Counter(), "taken": Counter(), "healing": Counter()}
        for x in f["fights"]:
            for k in total:
                total[k].update(x.get(k) or {})
        dmg = order(total["damage"])
        if len(dmg) >= 2:
            lines.append(f"傷害排名（高到低）：{'、'.join(dmg[:6])}" + (f"；{me}排第 {dmg.index(me) + 1}（共 {len(dmg)} 人）" if me in dmg else ""))
        if total["taken"]:
            lines.append(f"挨打最多的：{order(total['taken'])[0]}")
        if total["healing"]:
            lines.append(f"補血的：{order(total['healing'])[0]}")
    for x in f["levels"]:
        lines.append(f"升到 {x['level']} 級" + (f"：人在{x['where']}" if x.get("where") else "") + (f"，{x['by']}" if x.get("by") else ""))
    if len(f.get("story") or []) >= 2:
        lines.append("事情的先後（不要講反）：" + " → ".join(f["story"]))
    if f["deaths"]:
        def death(x: Dict[str, Any]) -> str:
            where = x.get("zone") or "不明的地方"
            if x.get("how"):
                return f"在{where}{x['how']}"
            if x.get("by"):
                return f"在{where}被{'和'.join(x['by'])}打死"
            return f"在{where}（不知道被什麼打死）"
        lines.append(f"自己陣亡 {len(f['deaths'])} 次：" + "；".join(death(x) for x in f["deaths"])
                     + "。誰打死的只照這裡寫；沒寫的就不要猜是誰，也不要拿下面打倒的怪來當兇手。")
    if f["kills"]:
        lines.append(f"自己打倒的怪（是我殺的，不是殺我的）：{about(f['kills'])}隻，最多的是（多到少）：" + "、".join(n for n, _ in f["top_kills"]))
    if f.get("flights"):
        lines.append("搭飛行點：" + "、".join(f"{x['from']} → {x['to']}" for x in f["flights"]))
    way = f.get("travel") or {}
    own = sum(way.get(k, 0) for k in ("walk", "mount", "swim", "ghost"))
    if own >= 1000:
        parts_ = [f"{n} {km(way[k])} 公里" + (f"（其中 {km(way['walk_fast'])} 公里是變形或加速跑的）"
                                              if k == "walk" and way.get("walk_fast", 0) >= 200 else "")
                  for k, n in (("walk", "步行"), ("mount", "騎馬"), ("swim", "游泳"), ("ghost", "死掉跑回屍體")) if way.get(k, 0) >= 200]
        lines.append(f"自己一路走了約 {km(own)} 公里（{'、'.join(parts_)}）" + (f"，另外搭飛行點 {km(way['taxi'])} 公里" if way.get("taxi", 0) >= 500 else "")
                     + "。走得特別遠（像跑腿任務跑了大半個地區）可以拿來寫，平常的就不用特別提。")
    if f["quests"]:
        times = Counter(f["quests"])
        lines.append(f"交了 {about(len(f['quests']))} 次任務：" + "、".join(
            q + (f"（一連串交了 {times[q]} 次）" if times[q] > 1 else "") for q in list(times)[:8]))
    m = f.get("main_quest")
    if m:
        def goal(g: Dict[str, Any]) -> str:
            n = f"{g['goal']}（{g['have']}/{g['need']}）" if g.get("need") else g["goal"]
            return n + (f"，是打倒{g['from']}拿到的" if g.get("from") else "")
        lines.append(f"這一段的主線（花最多力氣的事）：任務「{m['name']}」" + (f"，一連串交了 {m['times']} 次" if m["times"] > 1 else "")
                     + (f"；過程：{'、'.join(goal(g) for g in m['goals'])}" if m["goals"] else "")
                     + (f"；換到：{'、'.join(m['rewards'])}" if m["rewards"] else "")
                     + "。貼文以這條主線為主角，寫出過程裡最有畫面的一刻；其他任務、飛行和拿到的東西一兩句帶過就好，不要拿物品當結尾的笑點。")
    rewards = [x for x in f["loot"] if x.get("for")]
    found = [x for x in f["loot"] if not x.get("for")]
    if rewards:
        lines.append("交任務拿到的獎勵（是任務給的，不是打怪撿的）：" + "、".join(f"{x['name']}（「{x['for']}」的獎勵）" for x in rewards[:4]))
    if found:
        lines.append("打怪或撿到的東西：" + "、".join(x["name"] for x in found[:4]))
    for x in f["trades"][:2]:
        lines.append(f"和 {x['with']} 交易" + (f"，拿到 {'、'.join(x['got'][:3])}" if x["got"] else "") + (f"，給了 {'、'.join(x['gave'][:3])}" if x["gave"] else ""))
    if f["achievements"]:
        lines.append("成就：" + "、".join(f["achievements"]))
    if abs(f["money"]) >= 100:
        lines.append(f"身上的錢{'多' if f['money'] > 0 else '少'}了{rough(f['money'])}")
    big = [x for x in f.get("spent") or [] if x["copper"] >= 1000]
    if big:
        lines.append("錢花在哪（照實寫，不要把花錢算到別的事頭上）：" + "、".join(
            f"{x['for']}" + (f"（在{x['where']}）" if x.get("where") else "") + f"花了{rough(x['copper'])}" for x in big[:3]))
    if f.get("learned"):
        lines.append("新學到的技能：" + "、".join(f["learned"]))
    if post.get("threads") or post.get("recent") or post.get("last_hook"):
        lines.append("## 連續劇（跟之前的貼文接得上的地方）")
        lines += [f"- {x}" for x in post.get("threads") or []]
        if post.get("last_hook"):
            lines.append(f"上一則結尾留的話（這次的事正好碰到它講的）：「{post['last_hook']}」")
        if post.get("hooks"):
            lines.append("用過的結尾：" + "／".join(post["hooks"]))
        for x in post.get("recent") or []:
            lines.append(f"之前的貼文（{x['title']}）：{x['caption']}")
    if post.get("note"):
        lines.append(f"## 玩家自己補充（當事人說的真相，也是這則要寫的重點）\n{post['note']}")
    return "\n".join(lines) + "\n\n" + RULES.format(tone=TONES.get(tone, TONES["funny"])[1])


def paint(cfg: Dict[str, str], prompt: str) -> bytes:
    """A picture from a service that paints through the chat-completions protocol and answers with the
    picture's address (Poe's image models)."""
    import httpx
    r = httpx.post(cfg["llm_base"].rstrip("/") + "/chat/completions", timeout=600, headers={"Authorization": f"Bearer {cfg['llm_key']}"},
                   json={"model": cfg["feed_image_model"], "messages": [{"role": "user", "content": prompt}]})
    if r.status_code != 200:
        raise RuntimeError(f"出圖服務回了 {r.status_code}：{r.text[:300]}")
    found = re.search(r"https://[^\s)\"']+", str(r.json()["choices"][0]["message"].get("content") or ""))
    if not found:
        raise RuntimeError("出圖服務沒有回傳圖片的網址")
    got = httpx.get(found.group(0), timeout=120, follow_redirects=True)
    if got.status_code != 200 or not got.content:
        raise RuntimeError(f"圖片抓不下來（{got.status_code}）")
    return got.content


def as_jpeg(data: bytes, side: int = 1080) -> bytes:
    """The picture as a JPEG no larger than `side`: what a model gives is a few megabytes of PNG."""
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((side, side))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=86)
    return out.getvalue()


def register(app, db, reader: Callable, folder: str, llm: Optional[Callable] = None, painter: Optional[Callable] = None,
             writer: Optional[Callable] = None, wait_for_rewrites: bool = False, friends: Optional[Callable] = None,
             owner: Optional[Callable] = None, giver: Optional[Callable] = None, listener: Optional[Callable] = None,
             shot_path: Optional[Callable] = None, shot_meta: Optional[Callable] = None) -> Callable:
    """`reader`: a dependency giving the characters a request may read the feed of (None: every one); `writer`:
    the same for the one who may add a word to their posts; `friends`: a dependency giving the friends' characters a
    request may read too, each with whose it is ({} by default); `owner`: whose 個人頁 a writer's is (the person's key).
    `shot_path`: where a game screenshot's file is (shots.py), for the ones its owner puts with a post; `shot_meta`: what
    a frame may say of it to anyone (Shots.public), kept with it when it is put with a post. `listener`: whose 通知 a
    request reads, as (the account as `giver` has it, their friends' characters as `friends`): by default the giver and
    friends of the request (a signed-in browser); main.py lets a sync token read the notices of the account bound to it.
    `wait_for_rewrites`: a note's rewrite is done before
    the answer (tests).
    Returns `tick`, one look for stretches to tell (the server takes it by itself every few minutes)."""
    from .studio import Unreadable, chat, parse
    llm, painter, writer = llm or chat, painter or paint, writer or reader
    friends = friends or (lambda: {})
    owner = owner or (lambda: "*")
    giver = giver or (lambda: None)

    def browser_listener(pals: Dict[str, Dict[str, Any]] = Depends(friends), me=Depends(giver)):
        return me, pals
    listener = listener or browser_listener
    only = [Depends(local_only)]
    busy = threading.Lock()
    state: Dict[str, Any] = {"last": None, "error": None}
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS feed_posts (id TEXT PRIMARY KEY, character_id TEXT NOT NULL, kind TEXT NOT NULL, "
                     "started_at TEXT NOT NULL, ended_at TEXT NOT NULL, title TEXT, facts TEXT NOT NULL, caption TEXT, tags TEXT, "
                     "image_prompt TEXT, image TEXT, state TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, error TEXT, "
                     "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE (character_id, kind, started_at))")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_feed_char_time ON feed_posts(character_id, ended_at)")
        # 個人頁: a person's posts at a link of their own (owner: the person's key, '*' for the server's own token)
        conn.execute("CREATE TABLE IF NOT EXISTS feed_pages (owner TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE, open INTEGER NOT NULL DEFAULT 0, "
                     "characters TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
        # 增益: a buff a reader gives a post, one each (giving another changes it), kept for good. giver: the Google account's key
        # (never sent out); name and picture: as they were when it was given
        conn.execute("CREATE TABLE IF NOT EXISTS feed_buffs (post_id TEXT NOT NULL, giver TEXT NOT NULL, buff TEXT NOT NULL, name TEXT, "
                     "picture TEXT, created_at TEXT NOT NULL, PRIMARY KEY (post_id, giver))")
        # /roll: 1 to 100, thrown by the server, once each on a post; just for fun
        conn.execute("CREATE TABLE IF NOT EXISTS feed_rolls (post_id TEXT NOT NULL, giver TEXT NOT NULL, points INTEGER NOT NULL, name TEXT, "
                     "picture TEXT, created_at TEXT NOT NULL, PRIMARY KEY (post_id, giver))")
        # 留言: a few words a reader leaves on a post. giver: the Google account's key (never sent out); name and picture: as
        # they were when it was left. Not shown on a 個人頁
        conn.execute("CREATE TABLE IF NOT EXISTS feed_comments (id TEXT PRIMARY KEY, post_id TEXT NOT NULL, giver TEXT NOT NULL, name TEXT, "
                     "picture TEXT, text TEXT NOT NULL, created_at TEXT NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_feed_comments_post ON feed_comments(post_id, created_at)")
        for table in ("feed_rolls", "feed_comments"):        # the order they were left in, where two have one moment
            dbconn.add_seq(conn, table)
        have = set(dbconn.columns(conn, "feed_posts"))
        for col, kind in (("note", "TEXT"), ("hook", "TEXT"), ("threads", "TEXT"), ("redo", "INTEGER NOT NULL DEFAULT 0"), ("complex", "INTEGER"), ("angles", "TEXT"), ("shots", "TEXT"), ("ready_at", "TEXT"),
                          ("tone", "TEXT"), ("look", "TEXT")):
            if col not in have:                      # added after the first servers had the table
                conn.execute(f"ALTER TABLE feed_posts ADD COLUMN {col} {kind}")
        if "cast_at" not in set(dbconn.columns(conn, "feed_buffs")):
            conn.execute("ALTER TABLE feed_buffs ADD COLUMN cast_at TEXT")   # when last cast (given or changed); created_at: first given
        conn.execute("UPDATE feed_posts SET redo=0 WHERE redo!=0")       # a rewrite the server stopped in the middle of
        # ready_at: when a post first went up (what a friend is told of); the posts up before it was kept: their last change
        conn.execute("UPDATE feed_posts SET ready_at=updated_at WHERE ready_at IS NULL AND state='ready'")
        # 走了多遠 (addon 0.4.9): the posts made before it are given it once, from the position samples still kept
        if dbconn.has_table(conn, "events"):                 # not there for a feed on its own, in tests
            sizes(conn)
            for row in conn.execute("SELECT id, character_id, started_at, ended_at, facts FROM feed_posts WHERE kind!='level'").fetchall():
                f = json.loads(row["facts"] or "{}")
                if not isinstance(f, dict) or "travel" in f:
                    continue
                ev = conn.execute("SELECT timestamp, event_type, payload_json FROM events WHERE character_id=? AND timestamp>=? AND timestamp<=? "
                                  "AND event_type IN ('LOCATION_SAMPLE','FLIGHT_STARTED','FLIGHT_ENDED') ORDER BY timestamp, event_id",
                                  (row["character_id"], row["started_at"], row["ended_at"])).fetchall()
                f["travel"] = travel([(_at(e["timestamp"]), e["event_type"], json.loads(e["payload_json"])) for e in ev])
                conn.execute("UPDATE feed_posts SET facts=? WHERE id=?", (json.dumps(f, ensure_ascii=False), row["id"]))
        # 通知: up to when a person (the Google account's key) has looked at theirs
        conn.execute("CREATE TABLE IF NOT EXISTS feed_seen (who TEXT PRIMARY KEY, seen_at TEXT NOT NULL)")

    def config(conn) -> Dict[str, str]:
        keys = ("llm_base", "llm_key", "llm_model", *DEFAULTS)
        return {k: narration.setting(conn, k, DEFAULTS.get(k, "https://api.poe.com/v1" if k == "llm_base" else "")) or "" for k in keys}

    def told(cfg: Dict[str, str], key: str = "feed_characters") -> List[str]:
        try:
            return [c for c in json.loads(cfg[key]) if isinstance(c, str)]
        except ValueError:
            return []

    def by_hand(cfg: Dict[str, str]) -> List[str]:
        return told(cfg, "feed_manual")

    def styles(cfg: Dict[str, str]) -> Dict[str, Dict[str, str]]:
        """Each character's own ways (its owner chose in 製作貼文): {id: {"tone": …, "look": …}}; empty: the site's."""
        try:
            got = json.loads(cfg["feed_styles"] or "{}")
            return {k: v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}
        except ValueError:
            return {}

    def styled(conn, cid: str, tone: Optional[str] = None, look: Optional[str] = None, told: Optional[str] = None) -> Dict[str, str]:
        """The settings a character's post is made with: the site's, with its own tone and look if its owner chose them
        (a look chosen for it wins over the site's own words for the painter); random: one picked for this post (a look:
        one that goes with the tone, PAIRS). `tone` / `look`: chosen for this one post (換風格), over the character's;
        `told`: the tone its words were written in, when only its picture is painted again."""
        cfg = config(conn)
        mine = styles(cfg).get(cid) or {}
        tone, look = tone or mine.get("tone"), look or mine.get("look")
        if tone == RANDOM:
            tone = random.choice(list(TONES))
        if tone in TONES:
            cfg["feed_tone"] = tone
        if look == RANDOM:
            look = random.choice(PAIRS.get(told or cfg["feed_tone"]) or list(LOOKS))
        if look in LOOKS:
            cfg["feed_look"], cfg["feed_image_style"] = look, ""
        return cfg

    def put(conn, key: str, ids) -> None:
        conn.execute("INSERT INTO narration_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(sorted(ids))))

    def who_is(conn, cid: str) -> Dict[str, Any]:
        r = conn.execute("SELECT name, full_name, race, class, level FROM characters WHERE id=?", (cid,)).fetchone()
        return dict(r) if r else {"name": None}

    def kin_of(conn, cid: str) -> List[Dict[str, Any]]:
        """The player's other characters (the ones synced with the same token), highest level first."""
        if not dbconn.has_table(conn, "token_characters"):     # no sync tokens in this database
            return []
        rows = conn.execute("SELECT DISTINCT c.id, c.name, c.class, c.level FROM token_characters a JOIN token_characters b ON b.token=a.token "
                            "JOIN characters c ON c.id=b.character_id WHERE a.character_id=? AND b.character_id!=? "
                            "ORDER BY c.level DESC LIMIT 3", (cid, cid)).fetchall()
        return [{"name": r["name"], "class": r["class"], "level": r["level"]} for r in rows if r["name"]]

    def untold(conn, cid: str, now: datetime, days: float, playing: bool = False) -> List[Dict[str, Any]]:
        """The posts of the character's stretches that ended and are not noted yet, oldest first. With `playing`,
        also those of the stretch still being played (marked `playing`): the owner says it ends here."""
        since = now - timedelta(days=days)
        rows = conn.execute("SELECT timestamp, event_type, payload_json FROM events WHERE character_id=? AND timestamp>=? AND timestamp<=? "
                            "ORDER BY timestamp, event_id", (cid, _z(since - timedelta(days=1)), _z(now))).fetchall()
        events = [(_at(r["timestamp"]), r["event_type"], json.loads(r["payload_json"])) for r in rows]
        sizes(conn)
        who, out = who_is(conn, cid), []
        for part in stretches(events):
            active = [e[0] for e in part if e[1] not in IDLE]
            if not active or part[0][0] < since:
                continue                             # nothing done, or began before what is looked at (maybe cut)
            going = (now - max(active)).total_seconds() <= GAP
            if going and not playing:
                continue                             # still being played
            a, b = _z(part[0][0]), _z(part[-1][0])
            told_to = conn.execute("SELECT MAX(ended_at) FROM feed_posts WHERE character_id=? AND kind='diary' AND started_at<=? AND ended_at>=?",
                                   (cid, b, a)).fetchone()[0]
            if told_to:
                # told already; what was played on after a post made by hand before the stretch ended is a stretch
                # of its own (a few late events only, after one that ended, come to nothing: not worth a post)
                part = [e for e in part if e[0] > _at(told_to)]
                if not any(e[1] not in IDLE for e in part):
                    continue
                a, b = _z(part[0][0]), _z(part[-1][0])
            last = conn.execute("SELECT MAX(ended_at) FROM feed_posts WHERE character_id=? AND ended_at<?", (cid, a)).fetchone()[0]
            last = max([x for x in (last, *(p["ended_at"] for p in out)) if x and x < a], default=None)
            quiet_ok = last is None or (part[0][0] - _at(last)).total_seconds() > SILENCE
            out += [{**p, "playing": going} for p in planned(part, who, quiet_ok) if not conn.execute(
                "SELECT 1 FROM feed_posts WHERE character_id=? AND kind=? AND started_at=?", (cid, p["kind"], p["started_at"])).fetchone()]
        return sorted(out, key=lambda p: (p["started_at"], p["kind"] != "diary"))

    def note_down(conn, cid: str, p: Dict[str, Any], now: datetime, state: str = "pending") -> Optional[str]:
        post_id = uuid.uuid4().hex
        n = conn.execute("INSERT INTO feed_posts (id, character_id, kind, started_at, ended_at, title, facts, state, created_at, updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING", (post_id, cid, p["kind"], p["started_at"], p["ended_at"], p["title"],
                                                          json.dumps(p["facts"], ensure_ascii=False), state, _z(now), _z(now))).rowcount
        return post_id if n else None

    def look(conn, cid: str, now: datetime, days: float, state: str = "pending") -> int:
        """Note the posts of the character's stretches that ended and are not noted yet. How many."""
        return sum(1 for p in untold(conn, cid, now, days) if note_down(conn, cid, p, now, state))

    def painter_for(cfg: Dict[str, str], hard: Optional[int], kind: str = "diary") -> str:
        """The cheaper painter for a scene the writer called simple; the better one otherwise (and when it said nothing,
        and for a dungeon's post, always a party in a fight)."""
        lite = cfg["feed_image_model_lite"].strip()
        lite = "" if lite == "none" else lite        # an empty setting reads as the default, so "none" is kept for none
        return lite if lite and hard == 0 and kind != "dungeon" else cfg["feed_image_model"]

    def save_picture(cfg: Dict[str, str], scene: str, hard: Optional[int] = None, kind: str = "diary") -> str:
        name = uuid.uuid4().hex + ".jpg"
        own = cfg["feed_image_style"].strip()
        key = cfg["feed_look"] if cfg["feed_look"] in LOOKS else "comic"
        look = own or LOOKS[key][1]
        lock = "" if own else f" The whole image must look like {LOCKS[key]}."
        data = as_jpeg(painter({**cfg, "feed_image_model": painter_for(cfg, hard, kind)}, look + NO_TEXT + " " + scene + lock))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(data)
        return name

    def drop_picture(name: Optional[str]) -> None:
        if name:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass

    def look_of(cfg: Dict[str, str]) -> Optional[str]:
        """The look a picture is painted in, as kept with its post: a key of LOOKS; None: the back office's own words."""
        return None if cfg["feed_image_style"].strip() else cfg["feed_look"] if cfg["feed_look"] in LOOKS else "comic"

    def make(post_id: str, picture: bool = True, tone: Optional[str] = None, look: Optional[str] = None, keep_picture: bool = False) -> None:
        """Write and paint one noted post. Without `picture`: written only, a draft its owner looks at first
        (state `draft`; one being written for the first time is `writing`). `tone` / `look`: this post's own (換風格);
        `keep_picture`: a post that is up written again, its picture (and the scene it was painted from) kept."""
        with db() as conn:
            row = conn.execute("SELECT * FROM feed_posts WHERE id=?", (post_id,)).fetchone()
            if row is None:
                return
            cfg, who = styled(conn, row["character_id"], tone, look), {**who_is(conn, row["character_id"]), "kin": kin_of(conn, row["character_id"])}
            keep_picture = keep_picture and bool(row["image"])
            conn.execute("UPDATE feed_posts SET tries=tries+1 WHERE id=?", (post_id,))
        try:
            if not cfg["llm_key"] or not cfg["llm_model"]:
                raise RuntimeError("旁白後台還沒有設定語言模型的金鑰和模型")
            post = {"kind": row["kind"], "title": row["title"], "facts": json.loads(row["facts"]), "note": row["note"]}
            with db() as conn:                       # the serial: what the diaries before this one hold
                past = conn.execute("SELECT kind, title, facts, caption, hook, ended_at FROM feed_posts WHERE character_id=? AND started_at<? AND id!=? "
                                    "AND caption IS NOT NULL ORDER BY started_at DESC LIMIT 12", (row["character_id"], row["started_at"], post_id)).fetchall()
            diaries = [r for r in past if r["kind"] == "diary" and r["ended_at"] < row["started_at"]]      # not its own stretch's
            post["threads"] = threads([json.loads(r["facts"]) for r in diaries], post["facts"], row["kind"]) if row["kind"] != "level" else []
            post["recent"] = [{"title": f"{KINDS.get(r['kind'], r['kind'])}・{r['title']}", "caption": r["caption"].replace("\n", " ")[:220]} for r in past[:3]]
            # the line the last diary ended on is brought up only when this stretch touches what it spoke of
            f = post["facts"]
            names = [*f.get("zones", []), *(d["name"] for d in f.get("dungeons", [])), *(n for n, _ in f.get("top_kills", [])),
                     *(m["name"] for m in f.get("party", []))]
            last = next((r["hook"] for r in diaries[:1] if r["hook"]), None) if row["kind"] == "diary" else None
            post["last_hook"] = last if last and any(n and n in last for n in names) else None
            post["hooks"] = [r["hook"] for r in past[:4] if r["hook"]]
            for again in (False, True):              # an answer that cannot be read (cut off, mostly) is asked for once more
                try:
                    got = parse(llm(cfg, SYSTEM, brief(post, who, cfg["feed_tone"])), None)
                    break
                except Unreadable:
                    if again:
                        raise
            caption, scene = str(got.get("caption") or "").strip()[:1200], str(got.get("image") or "").strip()[:1500]
            if not caption or not scene:
                raise RuntimeError("模型的回答裡沒有 caption 或 image")
            tags = [str(t).lstrip("#＃").strip()[:16] for t in (got.get("tags") or []) if str(t).strip()][:5]
            hook = str(got.get("hook") or "").strip()[:60] or None
            angles = [str(a).strip()[:60] for a in (got.get("angles") or []) if str(a).strip()][:3] if isinstance(got.get("angles"), list) else []
            hard = None if not isinstance(got.get("complex"), bool) else int(got["complex"])
            if keep_picture:
                name, scene, hard, look = row["image"], row["image_prompt"] or scene, row["complex"], row["look"]
            else:
                name = save_picture(cfg, scene, hard, row["kind"]) if picture else None
                look = look_of(cfg) if picture else row["look"]      # a draft: the look chosen for it, if one was
            with db() as conn:
                old = conn.execute("SELECT image FROM feed_posts WHERE id=?", (post_id,)).fetchone()
                now = _z(datetime.now(timezone.utc))
                conn.execute("UPDATE feed_posts SET caption=?, tags=?, image_prompt=?, image=?, hook=?, angles=?, threads=?, state=?, redo=0, error=NULL, "
                             "complex=?, tone=?, look=?, updated_at=?, ready_at=CASE WHEN state='ready' OR ?='ready' THEN COALESCE(ready_at, ?) END WHERE id=?",
                             (caption, json.dumps(tags, ensure_ascii=False), scene, name, hook, json.dumps(angles, ensure_ascii=False),
                              json.dumps(post["threads"], ensure_ascii=False), "ready" if picture else "draft",
                              hard, cfg["feed_tone"] if cfg["feed_tone"] in TONES else None, look, now, "ready" if picture else "draft", now, post_id))
            if old and old["image"] != name:
                drop_picture(old["image"])
        except Exception as e:                       # kept with the post: the next look tries it again
            with db() as conn:                       # a post that was up stays up as it was when its rewrite fails; a draft stays a draft
                conn.execute("UPDATE feed_posts SET state=CASE WHEN state IN ('writing','draft') THEN state WHEN redo=1 THEN 'ready' ELSE 'failed' END, "
                             "redo=0, error=?, updated_at=? WHERE id=?", (f"{type(e).__name__}: {e}"[:600], _z(datetime.now(timezone.utc)), post_id))

    def repaint(post_id: str, look: str) -> None:
        """換風格, the picture only: a post that is up painted again in `look` from the scene it was painted from; its words stay."""
        with db() as conn:
            row = conn.execute("SELECT image, image_prompt, complex, kind, character_id, tone FROM feed_posts WHERE id=? AND state='ready'", (post_id,)).fetchone()
            cfg = styled(conn, row["character_id"], None, look, row["tone"]) if row else config(conn)
        try:
            if row is None or not row["image_prompt"]:
                raise RuntimeError("這則沒有畫面的描述，要連文字一起重寫")
            name = save_picture(cfg, row["image_prompt"], row["complex"], row["kind"])
            with db() as conn:
                if not conn.execute("UPDATE feed_posts SET image=?, look=?, redo=0, error=NULL, updated_at=? WHERE id=? AND state='ready'",
                                    (name, look_of(cfg), _z(datetime.now(timezone.utc)), post_id)).rowcount:
                    drop_picture(name)
                    return
            if row["image"] != name:
                drop_picture(row["image"])
        except Exception as e:
            with db() as conn:
                conn.execute("UPDATE feed_posts SET redo=0, error=?, updated_at=? WHERE id=?", (f"{type(e).__name__}: {e}"[:600], _z(datetime.now(timezone.utc)), post_id))

    def paint_draft(post_id: str) -> None:
        """A draft's picture, painted from the scene written with it; then it is up."""
        with db() as conn:
            row = conn.execute("SELECT image_prompt, complex, kind, character_id, tone, look FROM feed_posts WHERE id=? AND state='draft'", (post_id,)).fetchone()
            cfg = styled(conn, row["character_id"], None, row["look"], row["tone"]) if row else config(conn)
        try:
            if row is None or not row["image_prompt"]:
                raise RuntimeError("這則草稿沒有畫面的描述")
            name = save_picture(cfg, row["image_prompt"], row["complex"], row["kind"])
            with db() as conn:
                if not conn.execute("UPDATE feed_posts SET image=?, look=?, state='ready', redo=0, error=NULL, updated_at=?, ready_at=COALESCE(ready_at, ?) "
                                    "WHERE id=? AND state='draft'", (name, look_of(cfg), _z(datetime.now(timezone.utc)), _z(datetime.now(timezone.utc)), post_id)).rowcount:
                    drop_picture(name)               # dropped while it was being painted
        except Exception as e:
            with db() as conn:
                conn.execute("UPDATE feed_posts SET redo=0, error=?, updated_at=? WHERE id=?", (f"{type(e).__name__}: {e}"[:600], _z(datetime.now(timezone.utc)), post_id))

    def tick(now: Optional[datetime] = None, days: float = DAYS, pictures: bool = True) -> Dict[str, int]:
        """One look: note the posts of every told character's finished stretches, then make what is noted.
        Without `pictures` (the server's own looks) what is noted is written only, as drafts whose picture the
        owner asks for; with them (the back office's 檢查 / 重寫) written, painted and put up."""
        if not busy.acquire(blocking=False):
            return {"noted": 0, "made": 0, "busy": 1}
        try:
            now = now or datetime.now(timezone.utc)
            with db() as conn:                       # a character made by hand is not looked at here: its owner says when
                cfg = config(conn)
                auto = [cid for cid in told(cfg) if cid not in by_hand(cfg)]
                noted = sum(look(conn, cid, now, days, "pending" if pictures else "writing") for cid in auto)
                todo = [(r["id"], r["state"] != "writing") for r in conn.execute(
                    "SELECT id, state FROM feed_posts WHERE state='pending' OR (state='failed' AND tries<?) "
                    f"OR (state='writing' AND tries<? AND character_id IN ({','.join('?' * len(auto)) or 'NULL'})) ORDER BY started_at",
                    (TRIES, TRIES, *auto))]
            for post_id, paint_too in todo:
                make(post_id, paint_too)
            ids = [i for i, _ in todo]
            with db() as conn:
                made = conn.execute(f"SELECT COUNT(*) FROM feed_posts WHERE state IN ('ready','draft') AND id IN ({','.join('?' * len(ids))})",
                                    ids).fetchone()[0] if ids else 0
            state.update(last=_z(datetime.now(timezone.utc)), error=None)
            return {"noted": noted, "made": made}
        except Exception as e:
            state.update(last=_z(datetime.now(timezone.utc)), error=f"{type(e).__name__}: {e}"[:300])
            raise
        finally:
            busy.release()

    def resume() -> None:
        """Drafts a restart cut off while they were written (writing, no words yet, no error): written now, oldest first."""
        if not busy.acquire(blocking=False):
            return
        try:
            with db() as conn:
                ids = [r["id"] for r in conn.execute("SELECT id FROM feed_posts WHERE state='writing' AND caption IS NULL AND error IS NULL "
                                                     "AND redo=0 ORDER BY started_at")]
            for post_id in ids:
                make(post_id, picture=False)
        finally:
            busy.release()

    def watch() -> None:
        threading.Thread(target=resume, daemon=True).start()
        def loop() -> None:
            import time
            while True:
                time.sleep(EVERY)
                try:
                    with db() as conn:
                        cfg = config(conn)
                    if cfg["feed_auto"] == "1" and set(told(cfg)) - set(by_hand(cfg)):
                        tick(pictures=False)         # text first; the picture when the owner asks for it
                except Exception:                    # the next look tries again; what went wrong is in the back office's answer
                    pass
        threading.Thread(target=loop, daemon=True).start()
    app.router.on_startup.append(watch)              # only a server that is really started looks by itself

    # ------------------------------------------------------------------ reading: one's own posts, friends' (read only), a 個人頁 (public)
    def url_of(name: str) -> str:
        return f"/api/v1/feed/images/{name}"

    def shown(r, friends: Optional[Dict[str, Dict[str, Any]]] = None, pic: Callable[[str], str] = url_of, public: bool = False) -> Dict[str, Any]:
        """A post as the feed gives it. A friend's (`friend`: whose it is) or one on a 個人頁 is to be read only: `own` false,
        without the writer's other ways to tell it or the state of a rewrite."""
        friend = (friends or {}).get(r["character_id"])
        own = not friend and not public
        return {"id": r["id"], "character_id": r["character_id"], "name": r["full_name"] or r["name"], "class": r["class"], "kind": r["kind"],
                "kind_name": KINDS.get(r["kind"], r["kind"]), "title": r["title"], "started_at": r["started_at"], "ended_at": r["ended_at"],
                "caption": r["caption"], "tags": json.loads(r["tags"] or "[]"), "image": pic(r["image"]) if r["image"] else None,
                "facts": json.loads(r["facts"]), "awards": awards(json.loads(r["facts"]), r["name"] or "", r["kind"]),
                "threads": json.loads(r["threads"] or "[]"), "note": r["note"] if own else None, "own": own,
                "friend": {"name": friend["name"], "picture": friend.get("picture")} if friend else None,
                "rewriting": bool(r["redo"]) and own, "angles": json.loads(r["angles"] or "[]") if own else [],
                "rewrite_error": r["error"] if own and r["state"] == "ready" else None,
                "tone": r["tone"] if own else None, "look": r["look"] if own else None,      # what it was made in (None: not kept)
                "shots": [shot_out(x, pic) for x in shots_of(r)]}

    def shot_out(x: Dict[str, Any], pic: Callable[[str], str]) -> Dict[str, Any]:
        out = {"image": pic(x["file"]), "thumb": pic(x.get("thumb") or x["file"]), "taken_at": x["taken_at"]}
        if x.get("frame") and x["frame"] != "none" and x.get("meta"):
            out.update(frame=x["frame"], meta=x["meta"])
        return out

    def shots_of(r) -> List[Dict[str, Any]]:
        try:
            return [x for x in json.loads(r["shots"] or "[]") if isinstance(x, dict) and FILE.match(x.get("file") or "")]
        except (ValueError, IndexError, KeyError):
            return []

    def with_buffs(conn, posts: List[Dict[str, Any]], me: Optional[Dict[str, Any]], public: bool = False) -> None:
        """Each post's buffs (增益), first given first: which, from whom (on a 個人頁, from no one named) and whether it is
        `mine`; and whether the reader may give one (`can_buff`: signed in with Google, not on a 個人頁)."""
        got: Dict[str, List[Dict[str, Any]]] = {p["id"]: [] for p in posts}
        if posts:
            for r in conn.execute(f"SELECT * FROM feed_buffs WHERE post_id IN ({','.join('?' * len(got))}) ORDER BY created_at",
                                  list(got)).fetchall():
                if r["buff"] in BUFFS:
                    cast = r["cast_at"] or r["created_at"]
                    got[r["post_id"]].append({"buff": r["buff"], "label": BUFFS[r["buff"]], "mine": bool(me) and r["giver"] == me["sub"],
                                              "debuff": r["buff"] in DEBUFFS, "cast_at": cast,
                                              "faded": cast < _z(datetime.now(timezone.utc) - timedelta(days=BUFF_DAYS)),
                                              "name": None if public else r["name"], "picture": None if public else r["picture"]})
        rolls: Dict[str, List[Dict[str, Any]]] = {p["id"]: [] for p in posts}
        if posts:
            for r in conn.execute(f"SELECT * FROM feed_rolls WHERE post_id IN ({','.join('?' * len(rolls))}) ORDER BY created_at",
                                  list(rolls)).fetchall():
                rolls[r["post_id"]].append({"points": r["points"], "mine": bool(me) and r["giver"] == me["sub"],
                                            "name": None if public else r["name"], "picture": None if public else r["picture"]})
        said: Dict[str, List[Dict[str, Any]]] = {p["id"]: [] for p in posts}
        if posts and not public:                     # 留言: not on a 個人頁 (who said what stays among friends)
            for r in conn.execute(f"SELECT * FROM feed_comments WHERE post_id IN ({','.join('?' * len(said))}) ORDER BY created_at, seq",
                                  list(said)).fetchall():
                said[r["post_id"]].append({"id": r["id"], "name": r["name"] or "旅人", "picture": r["picture"], "text": r["text"],
                                           "at": r["created_at"], "mine": bool(me) and r["giver"] == me["sub"]})
        honor = titles(conn, [p["character_id"] for p in posts])
        for p in posts:
            p["buffs"], p["can_buff"] = got[p["id"]], bool(me) and not public
            p["honor"] = (honor.get(p["character_id"]) or {}).get("title")
            p["rolls"] = rolls[p["id"]]
            # a comment may be taken back by whoever left it, or by the post's owner
            p["comments"] = [{**c, "can_delete": c["mine"] or (bool(me) and p.get("own", False))} for c in said[p["id"]]]

    def titles(conn, chars: List[str]) -> Dict[str, Dict[str, Any]]:
        """Each character's 稱號 from the buffs its posts were given: {title, buff, label, count, total}; total alone (and
        title None) before any buff is given TITLE_AT times. Characters given none: not in it."""
        chars = list(dict.fromkeys(chars))
        if not chars:
            return {}
        got: Dict[str, Counter] = {}
        for r in conn.execute(f"SELECT p.character_id AS cid, b.buff, COUNT(*) AS n FROM feed_buffs b JOIN feed_posts p ON p.id=b.post_id "
                              f"WHERE p.state='ready' AND p.character_id IN ({','.join('?' * len(chars))}) GROUP BY p.character_id, b.buff", chars):
            if r["buff"] in BUFFS:
                got.setdefault(r["cid"], Counter())[r["buff"]] = r["n"]
        out = {}
        for cid, c in got.items():
            best = max(BUFFS, key=lambda k: (c[k], -list(BUFFS).index(k)))
            won = c[best] >= TITLE_AT
            out[cid] = {"title": TITLES[best] if won else None, "buff": best if won else None, "label": BUFFS[best] if won else None,
                        "count": c[best] if won else None, "total": sum(c.values())}
        return out

    def readable(mine: Optional[List[str]], friends: Dict[str, Dict[str, Any]]) -> Optional[List[str]]:
        """The characters whose posts may be read: one's own and what friends share (None: every one)."""
        return None if mine is None else [*mine, *(c for c in friends if c not in mine)]

    def within(seen: Optional[List[str]]) -> Tuple[List[str], List[Any]]:
        if seen is None:
            return ["p.state='ready'"], []
        return ["p.state='ready'", f"p.character_id IN ({','.join('?' * len(seen)) or 'NULL'})"], list(seen)

    def graded(conn, posts: List[Dict[str, Any]]) -> None:
        """What was got, with its quality (精良, 史詩…) where the post does not have it: the loot event does not say,
        the items worn or in the bags (the characters' snapshots) do, by name."""
        if not any(x.get("quality") is None for p in posts for x in p["facts"].get("loot") or []):
            return
        known: Dict[str, int] = {}
        for (raw,) in conn.execute("SELECT payload_json FROM character_snapshots"):
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            d = d.get("data", d) if isinstance(d, dict) else {}
            bags = d.get("bags") if isinstance(d.get("bags"), dict) else {}
            for e in (d.get("equipment") or []) + (bags.get("items") or []):
                if isinstance(e, dict) and e.get("name") and isinstance(e.get("quality"), int):
                    known[e["name"]] = e["quality"]
        for p in posts:
            for x in p["facts"].get("loot") or []:
                if x.get("quality") is None and x.get("name") in known:
                    x["quality"] = known[x["name"]]

    def night_of(conn, rows) -> Dict[str, str]:
        """Each post's night: the id of the diary of the stretch it is part of (a diary's own id), shown together
        as one card. A dungeon or a level whose diary is not up is a night of its own."""
        out: Dict[str, str] = {}
        for r in rows:
            d = None if r["kind"] == "diary" else conn.execute(
                "SELECT id FROM feed_posts WHERE character_id=? AND kind='diary' AND state='ready' AND started_at<=? AND ended_at>=? "
                "ORDER BY started_at DESC LIMIT 1", (r["character_id"], r["started_at"], r["started_at"])).fetchone()
            out[r["id"]] = d["id"] if d else r["id"]
        return out

    def listing(seen: Optional[List[str]], friends: Dict[str, Dict[str, Any]], character_id: Optional[str], before: Optional[str],
                limit: int, whose: Optional[str], pic: Callable[[str], str] = url_of, public: bool = False,
                me: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        where, args = within(seen)
        whole, whole_args = list(where), list(args)      # every character with a post, not only those on this page
        whom(where, args, friends, character_id, whose)
        if before:
            where.append("p.started_at<?")
            args.append(before)
        with db() as conn:
            rows = conn.execute("SELECT p.*, c.name, c.full_name, c.class FROM feed_posts p LEFT JOIN characters c ON c.id=p.character_id WHERE "
                                + " AND ".join(where) + " ORDER BY p.started_at DESC, p.kind LIMIT ?", (*args, limit + 1 + SPILL)).fetchall()
            # for the buttons that show one character: everyone with a post, the most recently played first
            who = conn.execute("SELECT p.character_id, COALESCE(c.full_name, c.name) AS name, MAX(p.started_at) AS last FROM feed_posts p "
                               "LEFT JOIN characters c ON c.id=p.character_id WHERE " + " AND ".join(whole)
                               + " GROUP BY p.character_id, c.full_name, c.name ORDER BY last DESC", whole_args).fetchall()
            nights = night_of(conn, rows)
            # a page does not end inside a night: the diary a dungeon or a level of its stretch goes with comes along
            cut = min(limit, len(rows))
            while cut < len(rows) and cut < limit + SPILL and nights[rows[cut - 1]["id"]] not in {r["id"] for r in rows[:cut]}:
                cut += 1
            posts = [{**shown(r, friends, pic, public), "night": nights[r["id"]]} for r in rows[:cut]]
            graded(conn, posts)
            with_buffs(conn, posts, me, public)
        return {"posts": posts, "next": posts[-1]["started_at"] if len(rows) > cut else None,
                "characters": [{"id": r["character_id"], "name": r["name"],
                                "friend": {k: friends[r["character_id"]].get(k) for k in ("name", "picture")} if r["character_id"] in friends else None}
                               for r in who]}

    def whom(where: List[str], args: List[Any], friends: Dict[str, Dict[str, Any]], character_id: Optional[str], whose: Optional[str]) -> None:
        if character_id:
            where.append("p.character_id=?")
            args.append(character_id)
        elif whose in ("mine", "friends"):
            theirs = list(friends)
            where.append(f"p.character_id {'NOT ' if whose == 'mine' else ''}IN ({','.join('?' * len(theirs)) or 'NULL'})")
            args += theirs

    FRESH, FRESH_DAYS = 10, 7

    def fresh_of(seen: Optional[List[str]], friends: Dict[str, Dict[str, Any]], character_id: Optional[str], whose: Optional[str],
                 since: Optional[str], pic: Callable[[str], str] = url_of, public: bool = False,
                 me: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """剛發的: posts that went up after `since` (of the last FRESH_DAYS days, at most FRESH, the latest up first), however
        long ago they were played, for the page to put on top till they are seen. `now`: the `since` for next time.
        No `since` (a first look): nothing, only `now`."""
        now = datetime.now(timezone.utc)
        if not since:
            return {"posts": [], "now": _z(now)}
        where, args = within(seen)
        whom(where, args, friends, character_id, whose)
        where.append("p.ready_at>?")
        args.append(max(since, _z(now - timedelta(days=FRESH_DAYS))))
        with db() as conn:
            rows = conn.execute("SELECT p.*, c.name, c.full_name, c.class FROM feed_posts p LEFT JOIN characters c ON c.id=p.character_id WHERE "
                                + " AND ".join(where) + " ORDER BY p.ready_at DESC LIMIT ?", (*args, FRESH)).fetchall()
            posts = [{**shown(r, friends, pic, public), "ready_at": r["ready_at"]} for r in rows]
            graded(conn, posts)
            with_buffs(conn, posts, me, public)
        return {"posts": posts, "now": _z(now)}

    def pictures(conn, where: List[str], args: List[Any], pic: Callable[[str], str], posts: int,
                 before: Optional[str] = None) -> Dict[str, Any]:
        """相簿: the pictures of the newest `posts` posts with any (from before `before`), the painted ones and the game
        screenshots put with posts (`shot`), newest first; `image` small, `full` at full size. `next`: the `before` of the page after (None: no more)."""
        w, a = list(where), list(args)
        if before:
            w.append("p.started_at<?")
            a.append(before)
        rows = conn.execute("SELECT id, kind, title, image, shots, started_at FROM feed_posts p WHERE " + " AND ".join(w)
                            + " AND (p.image IS NOT NULL OR p.shots IS NOT NULL) ORDER BY p.started_at DESC LIMIT ?", (*a, posts)).fetchall()
        album = []
        for r in rows:
            if r["image"]:
                album.append({"id": r["id"], "kind": r["kind"], "title": r["title"], "started_at": r["started_at"], "image": pic(r["image"]),
                              "full": pic(r["image"]), "shot": False})
            album += [{"id": r["id"], "kind": r["kind"], "title": r["title"], "started_at": x["taken_at"], "image": pic(x.get("thumb") or x["file"]),
                       "full": pic(x["file"]), "shot": True} for x in shots_of(r)]
        album.sort(key=lambda x: x["started_at"], reverse=True)
        return {"album": album, "next": rows[-1]["started_at"] if len(rows) == posts else None}

    def album_of(seen: Optional[List[str]], friends: Dict[str, Dict[str, Any]], character_id: Optional[str], before: Optional[str],
                 posts: int, pic: Callable[[str], str] = url_of) -> Dict[str, Any]:
        """The whole 相簿, a page at a time: of `character_id`, else of one's own characters (as the side column's)."""
        where, args = within(seen)
        if character_id:
            where.append("p.character_id=?")
            args.append(character_id)
        elif friends:
            where.append(f"p.character_id NOT IN ({','.join('?' * len(friends))})")
            args += list(friends)
        with db() as conn:
            return pictures(conn, where, args, pic, posts, before)

    def columns(seen: Optional[List[str]], own: Optional[List[str]], friends: Dict[str, Dict[str, Any]], character_id: Optional[str],
                tz: int, days: int, pic: Callable[[str], str] = url_of, private: bool = True) -> Dict[str, Any]:
        """The two side columns. Where a character is, when it was last on and how far to its next level: only `private`
        (the owner's own characters, never a friend's or on a 個人頁). The numbers, days and pictures: of `character_id`,
        else of one's own characters."""
        where, args = within(seen)
        shift, now = timedelta(minutes=tz), datetime.now(timezone.utc)
        with db() as conn:
            chars = []
            for r in conn.execute("SELECT p.character_id AS id, COUNT(*) AS posts, MAX(p.started_at) AS last, c.name, c.full_name, c.class, c.race, "
                                  "c.level FROM feed_posts p LEFT JOIN characters c ON c.id=p.character_id WHERE " + " AND ".join(where)
                                  + " GROUP BY p.character_id, c.name, c.full_name, c.class, c.race, c.level ORDER BY last DESC", args).fetchall():
                s = conn.execute("SELECT payload_json, captured_at FROM character_snapshots WHERE character_id=? ORDER BY captured_at DESC LIMIT 1",
                                 (r["id"],)).fetchone()
                d = json.loads(s["payload_json"]) if s else {}
                num = lambda k: d.get(k) if isinstance(d.get(k), int) else None
                friend = friends.get(r["id"])
                mine = private and not friend
                chars.append({"id": r["id"], "name": r["full_name"] or r["name"], "class": r["class"], "race": r["race"],
                              "level": num("level") or r["level"], "played": num("played_total"), "posts": r["posts"],
                              "friend": {k: friend.get(k) for k in ("name", "picture")} if friend else None,
                              **({"xp": num("xp"), "xp_max": num("xp_max"), "zone": d.get("zone_name"), "sub_zone": d.get("sub_zone"),
                                  "seen_at": s["captured_at"] if s else None} if mine else
                                 {"xp": None, "xp_max": None, "zone": None, "sub_zone": None, "seen_at": None})})
            if character_id:
                where.append("p.character_id=?")
                args.append(character_id)
            elif friends:
                where.append(f"p.character_id NOT IN ({','.join('?' * len(friends))})")
                args += list(friends)
            first = (now + shift).date() - timedelta(days=days - 1)
            begin = datetime(first.year, first.month, first.day, tzinfo=timezone.utc) - shift
            rows = conn.execute("SELECT kind, started_at, facts FROM feed_posts p WHERE " + " AND ".join(where) + " AND p.started_at>=?",
                                (*args, _z(begin))).fetchall()
            got = pictures(conn, where, args, pic, 12)
            album, more = got["album"][:9], len(got["album"]) > 9 or got["next"] is not None
        played: Counter = Counter()
        week = {"posts": 0, "minutes": 0, "days": 0, "kills": 0, "quests": 0, "deaths": 0, "bosses": 0, "levels": 0, "money": 0, "main": []}
        since = now - timedelta(days=7)
        for r in rows:
            f, t = json.loads(r["facts"]), _at(r["started_at"])
            if r["kind"] == "diary":
                played[(t + shift).date().isoformat()] += f.get("minutes") or 0
            if t < since:
                continue
            week["posts"] += 1
            if r["kind"] == "diary":
                week["minutes"] += f.get("minutes") or 0
                week["kills"] += f.get("kills") or 0
                week["quests"] += len(f.get("quests") or [])
                week["deaths"] += len(f.get("deaths") or [])
                week["bosses"] += len(f.get("fights") or [])
                week["levels"] += len(f.get("levels") or [])
                week["money"] += f.get("money") or 0
                m = f.get("main_quest")
                if m and m["name"] not in week["main"]:
                    week["main"].append(m["name"])
        today = (now + shift).date()
        week["days"] = sum(1 for k, v in played.items() if v and k > (today - timedelta(days=7)).isoformat())
        with db() as conn:
            honor = titles(conn, [c["id"] for c in chars])
        for c in chars:
            c["honor"] = honor.get(c["id"])
        return {"characters": chars, "week": week, "album": album, "album_more": more,
                "days": [{"date": (first + timedelta(days=i)).isoformat(), "minutes": played[(first + timedelta(days=i)).isoformat()]} for i in range(days)]}

    @app.get("/api/v1/feed")
    def feed(mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends), me=Depends(giver), character_id: Optional[str] = None,
             whose: Optional[str] = Query(None, pattern="^(mine|friends)$", description="only one's own posts, or only friends'"),
             before: Optional[str] = Query(None, description="`started_at` of the last post of the page before"), limit: int = Query(20, ge=1, le=50)):
        """冒險動態: the posts of the reader's characters and of what their friends share with them (a signed-in browser), newest
        first (by when its play began). A post is `caption` (written as the character), `tags`, `image` (painted; fetch it with
        the same token) and `facts` (the numbers of that stretch of play). `kind`: diary (a stretch of play), dungeon (a dungeon
        in a long one), level. A friend's says whose it is (`friend`) and is read only (`own` false)."""
        return listing(readable(mine, pals), pals, character_id, before, limit, whose, me=me)

    @app.get("/api/v1/feed/fresh")
    def fresh(mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends), me=Depends(giver), character_id: Optional[str] = None,
              whose: Optional[str] = Query(None, pattern="^(mine|friends)$"),
              since: Optional[str] = Query(None, description="`now` of the last look: posts that went up after it")):
        """剛發的: posts put up after `since`, however long ago they were played (a post may go up hours after the stretch,
        under newer ones); the page shows them on top till they are seen."""
        return fresh_of(readable(mine, pals), pals, character_id, whose, since, me=me)

    @app.get("/api/v1/feed/side")
    def side(mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends), character_id: Optional[str] = None,
             tz: int = Query(480, ge=-720, le=840, description="the reader's offset from UTC, in minutes: whose day a stretch is on"),
             days: int = Query(35, ge=7, le=91)):
        """What the feed's two side columns show. `characters`: everyone with a post (as /feed), each with its level and how many
        posts, and of one's own how far it is to the next (`xp` of `xp_max`) and where it was last seen; then, for
        `character_id` (or one's own), `week`: the last 7 days in numbers (from the diaries: each covers a whole stretch of
        play), `days`: minutes played a day for the last `days` days, oldest first, and `album`: the latest pictures."""
        return columns(readable(mine, pals), mine, pals, character_id, tz, days)

    @app.get("/api/v1/feed/album")
    def album(mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends), character_id: Optional[str] = None,
              before: Optional[str] = Query(None, description="`next` of the page before"), posts: int = Query(24, ge=1, le=60)):
        """相簿, all of it a page at a time: the pictures (painted, and game screenshots: `shot`) of the newest `posts` posts
        with any, of `character_id` or else of one's own characters, newest first. `next`: pass it as `before` for more."""
        return album_of(readable(mine, pals), pals, character_id, before, posts)

    def one(conn, post_id: str, mine: Optional[List[str]]):
        r = conn.execute("SELECT p.*, c.name, c.full_name, c.class FROM feed_posts p LEFT JOIN characters c ON c.id=p.character_id "
                         "WHERE p.id=? AND p.state='ready'", (post_id,)).fetchone()
        if r is None or (mine is not None and r["character_id"] not in mine):
            raise HTTPException(404, "no such post")
        return r

    @app.get("/api/v1/feed/posts/{post_id}")
    def post_of(post_id: str, mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends), me=Depends(giver)):
        """One post, as /feed gives it. `rewriting`: it is being written again after a note."""
        with db() as conn:
            out = shown(one(conn, post_id, readable(mine, pals)), pals)
            with_buffs(conn, [out], me)
            return out

    maps = os.path.join(os.path.dirname(folder), "maps")

    @app.get("/api/v1/feed/posts/{post_id}/track")
    def track(post_id: str, mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends)):
        """The way walked in the stretch's main zone, for the page to draw over the zone's map: {map_id, zone, points
        [[x, y], ...] (0 to 100, in order, at most TRACK of them)}; 404 when there is no map of it or too little way."""
        return track_of(post_id, readable(mine, pals))

    def track_of(post_id: str, mine: Optional[List[str]]) -> Dict[str, Any]:
        with db() as conn:
            r = one(conn, post_id, mine)
            rows = conn.execute("SELECT timestamp, payload_json FROM events WHERE character_id=? AND timestamp>=? AND timestamp<=? "
                                "AND event_type='LOCATION_SAMPLE' ORDER BY timestamp, event_id",
                                (r["character_id"], r["started_at"], r["ended_at"])).fetchall()
        return way(rows)

    def way(rows) -> Dict[str, Any]:
        at: Dict[int, List[List[float]]] = {}
        names: Dict[int, str] = {}
        for row in rows:
            q = json.loads(row["payload_json"])
            m, x, y = q.get("map_id"), q.get("x"), q.get("y")
            if isinstance(m, int) and isinstance(x, (int, float)) and isinstance(y, (int, float)) and 0 <= x <= 100 and 0 <= y <= 100:
                # the turns of the way since the sample before (addon 0.4.9), so a winding way is drawn winding
                way_ = q.get("path") if isinstance(q.get("path"), list) else []
                for i in range(0, len(way_) - 1, 2):
                    px, py = way_[i], way_[i + 1]
                    if isinstance(px, (int, float)) and isinstance(py, (int, float)) and 0 <= px <= 100 and 0 <= py <= 100:
                        at.setdefault(m, []).append([round(px, 1), round(py, 1)])
                at.setdefault(m, []).append([round(x, 1), round(y, 1)])
                names[m] = q.get("zone_name") or names.get(m)
        for m, pts in sorted(at.items(), key=lambda kv: -len(kv[1])):
            if not os.path.isfile(os.path.join(maps, f"{m}.jpg")):
                continue
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            if len(pts) < 8 or max(max(xs) - min(xs), max(ys) - min(ys)) < 4:
                break                                    # the main zone stood still: nothing worth drawing
            step = max(1, -(-len(pts) // TRACK))
            return {"map_id": m, "zone": names.get(m), "points": pts[::step] + ([pts[-1]] if (len(pts) - 1) % step else [])}
        raise HTTPException(404, "no way to draw")

    @app.get("/api/v1/feed/maps/{map_id}")
    def zone_map(map_id: int, mine: Optional[List[str]] = Depends(reader)):
        """A zone's map (the game's own, as the server has it), under the way drawn on a post."""
        return map_file(map_id)

    def map_file(map_id: int):
        path = os.path.join(maps, f"{map_id}.jpg")
        if not os.path.isfile(path):
            raise HTTPException(404, "no such map")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    NOTICE_DAYS, NOTICE_MAX = 30, 40

    @app.get("/api/v1/feed/notices")
    def notices(mine: Optional[List[str]] = Depends(reader), heard=Depends(listener)):
        """通知 of the signed-in person, newest first, of the last NOTICE_DAYS days: a friend's character put up a post
        (`post`), someone threw /roll on one's own post (`roll`, `points`) or gave it a buff (`buff`, `label`), or on a post
        one threw /roll on, someone after threw higher than all before them (`beat`: `points`, and `mine`, one's own);
        someone left a comment on one's own post (`comment`) or on another's one commented on too (`reply`), with `text`. `who` and
        `picture`: the friend's or the one who threw or gave (never their e-mail or key). `unread`: how many since the
        last look (POST …/seen); `seen_at` None: never looked. Not signed in with Google: `signed_in` false, nothing."""
        me, pals = heard
        if not me:
            return {"signed_in": False, "items": [], "unread": 0, "seen_at": None}
        since = _z(datetime.now(timezone.utc) - timedelta(days=NOTICE_DAYS))
        items: List[Dict[str, Any]] = []
        with db() as conn:
            seen = conn.execute("SELECT seen_at FROM feed_seen WHERE who=?", (me["sub"],)).fetchone()
            if mine is None:                         # every character: one's own are those that are not a friend's
                own_where, own_args = (f"p.character_id NOT IN ({','.join('?' * len(pals))})" if pals else "1"), list(pals)
            else:
                own = [c for c in mine if c not in pals]
                own_where, own_args = f"p.character_id IN ({','.join('?' * len(own)) or 'NULL'})", own
            for table, kind in (("feed_rolls", "roll"), ("feed_buffs", "buff")):
                extra = "x.points" if kind == "roll" else "x.buff"
                for r in conn.execute(f"SELECT p.id, p.title, p.character_id, x.name, x.picture, x.created_at, {extra} AS v FROM {table} x "
                                      f"JOIN feed_posts p ON p.id=x.post_id WHERE p.state='ready' AND {own_where} AND x.giver!=? AND x.created_at>=? "
                                      f"ORDER BY x.created_at DESC LIMIT ?", (*own_args, me["sub"], since, NOTICE_MAX)).fetchall():
                    if kind == "buff" and r["v"] not in BUFFS:
                        continue
                    items.append({"kind": kind, "at": r["created_at"], "post_id": r["id"], "title": r["title"], "who": r["name"] or "旅人",
                                  "picture": r["picture"], **({"points": r["v"]} if kind == "roll" else {"label": BUFFS[r["v"]]})})
            if pals:
                for r in conn.execute(f"SELECT p.id, p.title, p.character_id, p.ready_at, c.name, c.full_name FROM feed_posts p "
                                      f"LEFT JOIN characters c ON c.id=p.character_id WHERE p.state='ready' AND p.ready_at>=? "
                                      f"AND p.character_id IN ({','.join('?' * len(pals))}) ORDER BY p.ready_at DESC LIMIT ?",
                                      (since, *pals, NOTICE_MAX)).fetchall():
                    f = pals[r["character_id"]]
                    items.append({"kind": "post", "at": r["ready_at"], "post_id": r["id"], "title": r["title"], "who": f.get("name") or "好友",
                                  "picture": f.get("picture"), "character": r["full_name"] or r["name"]})
            # 被超過: on a post one rolled on, a later throw that is higher than every one before it (the new top)
            beaten = set()
            for r in conn.execute("SELECT DISTINCT x.post_id FROM feed_rolls x JOIN feed_posts p ON p.id=x.post_id WHERE x.giver=? AND p.state='ready' "
                                  "AND x.post_id IN (SELECT post_id FROM feed_rolls WHERE giver!=? AND created_at>=?)", (me["sub"], me["sub"], since)).fetchall():
                post = conn.execute("SELECT id, title, character_id FROM feed_posts WHERE id=?", (r["post_id"],)).fetchone()
                seen_by = readable(mine, pals)
                if seen_by is not None and post["character_id"] not in seen_by:
                    continue                             # no longer one's to read (a friend no longer shares it)
                best, my = 0, None
                for x in conn.execute("SELECT giver, points, name, picture, created_at FROM feed_rolls WHERE post_id=? ORDER BY created_at, seq",
                                      (post["id"],)).fetchall():
                    if x["giver"] == me["sub"]:
                        my = x["points"]
                    elif my is not None and x["points"] > best and x["points"] > my and x["created_at"] >= since:
                        items.append({"kind": "beat", "at": x["created_at"], "post_id": post["id"], "title": post["title"],
                                      "who": x["name"] or "旅人", "picture": x["picture"], "points": x["points"], "mine": my})
                        beaten.add((post["id"], x["created_at"], x["points"]))
                    best = max(best, x["points"])
            items = [x for x in items if not (x["kind"] == "roll" and (x["post_id"], x["at"], x["points"]) in beaten)]
            # 留言: on one's own posts; and on another's that one commented on, those left after one's own first
            snip = lambda t: t if len(t) <= 40 else t[:39] + "…"
            for r in conn.execute(f"SELECT p.id, p.title, x.name, x.picture, x.text, x.created_at FROM feed_comments x JOIN feed_posts p ON p.id=x.post_id "
                                  f"WHERE p.state='ready' AND {own_where} AND x.giver!=? AND x.created_at>=? ORDER BY x.created_at DESC LIMIT ?",
                                  (*own_args, me["sub"], since, NOTICE_MAX)).fetchall():
                items.append({"kind": "comment", "at": r["created_at"], "post_id": r["id"], "title": r["title"], "who": r["name"] or "旅人",
                              "picture": r["picture"], "text": snip(r["text"])})
            seen_by = readable(mine, pals)
            for r in conn.execute(f"SELECT p.id, p.title, p.character_id, x.name, x.picture, x.text, x.created_at FROM feed_comments x "
                                  f"JOIN feed_posts p ON p.id=x.post_id JOIN (SELECT post_id, MIN(seq) AS first FROM feed_comments WHERE giver=? "
                                  f"GROUP BY post_id) m ON m.post_id=x.post_id WHERE p.state='ready' AND NOT ({own_where}) AND x.giver!=? "
                                  f"AND x.seq>m.first AND x.created_at>=? ORDER BY x.created_at DESC LIMIT ?",
                                  (me["sub"], *own_args, me["sub"], since, NOTICE_MAX)).fetchall():
                if seen_by is not None and r["character_id"] not in seen_by:
                    continue
                items.append({"kind": "reply", "at": r["created_at"], "post_id": r["id"], "title": r["title"], "who": r["name"] or "旅人",
                              "picture": r["picture"], "text": snip(r["text"])})
        items.sort(key=lambda x: x["at"], reverse=True)
        items = items[:NOTICE_MAX]
        last = seen["seen_at"] if seen else None
        return {"signed_in": True, "items": items, "seen_at": last,
                "unread": sum(1 for x in items if last is None or x["at"] > last)}

    @app.post("/api/v1/feed/notices/seen")
    def notices_seen(me=Depends(giver)):
        """The signed-in person has looked at their 通知: those up to now are no longer unread."""
        if not me:
            raise HTTPException(401, "要用 Google 登入")
        now = _z(datetime.now(timezone.utc))
        with db() as conn:
            conn.execute("INSERT INTO feed_seen (who, seen_at) VALUES (?, ?) ON CONFLICT (who) DO UPDATE SET seen_at=excluded.seen_at", (me["sub"], now))
        return {"seen_at": now}

    @app.post("/api/v1/feed/posts/{post_id}/roll")
    def roll(post_id: str, mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends), me=Depends(giver)):
        """/roll on a post: the server throws 1 to 100, once each (a second throw keeps the first). The post as /feed gives it."""
        if not me:
            raise HTTPException(401, "要用 Google 登入才能擲骰")
        with db() as conn:
            one(conn, post_id, readable(mine, pals))
            conn.execute("INSERT INTO feed_rolls (post_id, giver, points, name, picture, created_at) VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                         (post_id, me["sub"], secrets.randbelow(100) + 1, me["name"], me.get("picture"), _z(datetime.now(timezone.utc))))
            out = shown(one(conn, post_id, readable(mine, pals)), pals)
            with_buffs(conn, [out], me)
            return out

    @app.post("/api/v1/feed/posts/{post_id}/comments")
    def comment(post_id: str, body: CommentIn, mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends),
                me=Depends(giver)):
        """留言 on a post one may read (one's own or a friend's), signed in with Google: a few words (200 at most). The post
        as /feed gives it, `comments` first left first."""
        if not me:
            raise HTTPException(401, "要用 Google 登入才能留言")
        text = body.text.strip()
        if not text:
            raise HTTPException(422, "留言不能是空的")
        with db() as conn:
            one(conn, post_id, readable(mine, pals))
            if conn.execute("SELECT COUNT(*) FROM feed_comments WHERE post_id=? AND giver=?", (post_id, me["sub"])).fetchone()[0] >= COMMENTS_EACH:
                raise HTTPException(429, f"在這則最多留 {COMMENTS_EACH} 則")
            conn.execute("INSERT INTO feed_comments (id, post_id, giver, name, picture, text, created_at) VALUES (?,?,?,?,?,?,?)",
                         (uuid.uuid4().hex, post_id, me["sub"], me["name"], me.get("picture"), text, _z(datetime.now(timezone.utc))))
            out = shown(one(conn, post_id, readable(mine, pals)), pals)
            with_buffs(conn, [out], me)
            return out

    @app.delete("/api/v1/feed/comments/{comment_id}")
    def uncomment(comment_id: str, mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends),
                  me=Depends(giver)):
        """A comment taken back: by whoever left it, or by the owner of the post it is on. The post as /feed gives it."""
        if not me:
            raise HTTPException(401, "要用 Google 登入")
        with db() as conn:
            c = conn.execute("SELECT post_id, giver FROM feed_comments WHERE id=?", (comment_id,)).fetchone()
            if c is None:
                raise HTTPException(404, "no such comment")
            post = shown(one(conn, c["post_id"], readable(mine, pals)), pals)
            if c["giver"] != me["sub"] and not post["own"]:
                raise HTTPException(403, "只能刪自己的留言，或自己貼文底下的")
            conn.execute("DELETE FROM feed_comments WHERE id=?", (comment_id,))
            out = shown(one(conn, c["post_id"], readable(mine, pals)), pals)
            with_buffs(conn, [out], me)
            return out

    @app.get("/api/v1/feed/buffs")
    def buff_list():
        """The buffs (增益) one may give a post: key and name."""
        return {"buffs": [{"buff": k, "label": v, "debuff": k in DEBUFFS} for k, v in BUFFS.items()]}

    @app.put("/api/v1/feed/posts/{post_id}/buff")
    def give_buff(post_id: str, body: BuffIn, mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends),
                  me=Depends(giver)):
        """Give a post one's buff (增益): one's own or a friend's, signed in with Google. One each: giving another changes it.
        It stays (faded after BUFF_DAYS; given again, the same or another, it is lit again); the post as /feed gives it."""
        if not me:
            raise HTTPException(401, "要用 Google 登入才能給增益")
        if body.buff not in BUFFS:
            raise HTTPException(422, "沒有這個增益")
        with db() as conn:
            one(conn, post_id, readable(mine, pals))
            at = _z(datetime.now(timezone.utc))
            conn.execute("INSERT INTO feed_buffs (post_id, giver, buff, name, picture, created_at, cast_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT (post_id, giver) "
                         "DO UPDATE SET buff=excluded.buff, name=excluded.name, picture=excluded.picture, cast_at=excluded.cast_at",
                         (post_id, me["sub"], body.buff, me["name"], me.get("picture"), at, at))
            out = shown(one(conn, post_id, readable(mine, pals)), pals)
            with_buffs(conn, [out], me)
            return out

    @app.post("/api/v1/feed/posts/{post_id}/restyle")
    def restyle(post_id: str, body: RestyleIn, mine: Optional[List[str]] = Depends(writer)):
        """換風格: a post that is up made again in a tone and/or look chosen for it (a key, or random). A tone: its words
        written again (and its picture painted again too if a look is given, else kept); a look alone: its picture painted
        again from the same scene, its words kept. It stays as it was till the new one is ready (`rewriting`)."""
        for value, known in ((body.tone, TONES), (body.look, LOOKS)):
            if value and value != RANDOM and value not in known:
                raise HTTPException(422, "no such style")
        if not body.tone and not body.look:
            raise HTTPException(422, "選一個文字或圖片風格")
        with db() as conn:
            r = one(conn, post_id, mine)
            if r["redo"]:
                raise HTTPException(409, "這一則還在重寫")
            conn.execute("UPDATE feed_posts SET redo=1, error=NULL WHERE id=?", (post_id,))
            out = shown(one(conn, post_id, mine))
        if body.tone:
            job = (make, post_id, True, body.tone, body.look, not body.look)
        else:
            job = (repaint, post_id, body.look)
        if wait_for_rewrites:
            job[0](*job[1:])
        else:
            threading.Thread(target=job[0], args=job[1:], daemon=True).start()
        return out

    @app.put("/api/v1/feed/posts/{post_id}/caption")
    def edit_caption(post_id: str, body: CaptionIn, mine: Optional[List[str]] = Depends(writer)):
        """改文字: the owner's own words for a post that is up, as they typed them (no rewrite, the picture stays);
        and its tags if given. Not while it is being written again."""
        caption = body.caption.strip()
        if not caption:
            raise HTTPException(422, "沒有文字")
        with db() as conn:
            r = one(conn, post_id, mine)
            if r["redo"]:
                raise HTTPException(409, "這一則還在重寫")
            if body.tags is not None:
                tags = [t.lstrip("#＃").strip()[:16] for t in body.tags if t.lstrip("#＃").strip()][:5]
                conn.execute("UPDATE feed_posts SET caption=?, tags=?, updated_at=? WHERE id=?",
                             (caption, json.dumps(tags, ensure_ascii=False), _z(datetime.now(timezone.utc)), post_id))
            else:
                conn.execute("UPDATE feed_posts SET caption=?, updated_at=? WHERE id=?", (caption, _z(datetime.now(timezone.utc)), post_id))
            return shown(one(conn, post_id, mine))

    @app.put("/api/v1/feed/posts/{post_id}/note")
    def note(post_id: str, body: NoteIn, mine: Optional[List[str]] = Depends(writer)):
        """補一句: what really happened, said by the one who was there (at most 300 characters; empty: taken
        back). The post is written and painted again with it as the truth; it stays as it was until the new
        one is ready (`rewriting`), and if that fails (`rewrite_error`)."""
        text = " ".join(body.text.split())
        with db() as conn:
            r = one(conn, post_id, mine)
            if r["redo"]:
                raise HTTPException(409, "這一則還在重寫")
            if text == (r["note"] or ""):
                return shown(r)
            conn.execute("UPDATE feed_posts SET note=?, redo=1, error=NULL WHERE id=?", (text or None, post_id))
            out = shown(one(conn, post_id, mine))
        # in the ways it was made (what its character is set to now is for new posts); one made before they were kept: its character's
        job = (post_id, True, r["tone"], r["look"])
        if wait_for_rewrites:
            make(*job)
        else:
            threading.Thread(target=make, args=job, daemon=True).start()
        return out

    @app.get("/api/v1/feed/images/{name}")
    def picture(name: str, mine: Optional[List[str]] = Depends(reader), pals: Dict[str, Dict[str, Any]] = Depends(friends)):
        """A post's picture (JPEG), for whoever may read the post."""
        return picture_of(name, readable(mine, pals))

    def picture_of(name: str, seen: Optional[List[str]]):
        if not FILE.match(name):
            raise HTTPException(404, "no such picture")
        with db() as conn:
            row = conn.execute("SELECT character_id FROM feed_posts WHERE image=?", (name,)).fetchone() \
                or conn.execute("SELECT character_id FROM feed_posts WHERE state='ready' AND shots LIKE ?", (f'%"{name}"%',)).fetchone()
        path = os.path.join(folder, name)
        if row is None or (seen is not None and row["character_id"] not in seen) or not os.path.isfile(path):
            raise HTTPException(404, "no such picture")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})

    # ------------------------------------------------------------------ 製作貼文: the owner makes their own, by hand or let be
    counted: Dict[str, Tuple[float, int]] = {}       # character: (when, how many posts are still untold), for a minute

    def later(fn: Callable, *args) -> None:
        if wait_for_rewrites:
            fn(*args)
        else:
            threading.Thread(target=fn, args=args, daemon=True).start()

    def owned(conn, cid: str, mine: Optional[List[str]]) -> Dict[str, str]:
        cfg = config(conn)
        if cid not in told(cfg) or (mine is not None and cid not in mine):
            raise HTTPException(404, "動態沒有替這個角色寫")
        return cfg

    def draft_of(conn, post_id: str, mine: Optional[List[str]]):
        r = conn.execute("SELECT * FROM feed_posts WHERE id=? AND state IN ('writing','draft')", (post_id,)).fetchone()
        if r is None:
            raise HTTPException(404, "no such draft")
        owned(conn, r["character_id"], mine)
        return r

    def waiting(conn, cid: str) -> int:
        import time
        hit = counted.get(cid)
        if not hit or time.monotonic() - hit[0] > 60:
            plans = untold(conn, cid, datetime.now(timezone.utc), BACK, playing=True)
            going = [p for p in plans if p["playing"]]
            now_part = None
            if going:                            # the stretch being played, already worth a post: it can be made now, by hand
                d = next((p for p in going if p["kind"] == "diary"), going[0])
                now_part = {"started_at": d["started_at"], "ended_at": d["ended_at"], "minutes": d["facts"].get("minutes"),
                            "posts": [KINDS[p["kind"]] for p in going]}
            hit = counted[cid] = (time.monotonic(), (len(plans) - len(going), now_part))
        return hit[1]

    def drafted(r, cfg: Dict[str, str]) -> Dict[str, Any]:
        who = painter_for(cfg, r["complex"], r["kind"])
        return {"painter": who, "cheap": who != cfg["feed_image_model"], "id": r["id"], "kind": r["kind"], "kind_name": KINDS.get(r["kind"], r["kind"]), "title": r["title"], "started_at": r["started_at"],
                "ended_at": r["ended_at"], "caption": r["caption"], "tags": json.loads(r["tags"] or "[]"), "state": r["state"],
                "note": r["note"], "angles": json.loads(r["angles"] or "[]"), "working": bool(r["redo"]) or (r["state"] == "writing" and busy.locked() and not r["error"]), "error": r["error"],
                "shots": [x["shot"] for x in shots_of(r)], "tone": r["tone"], "look": r["look"]}

    @app.get("/api/v1/feed/studio")
    def studio(mine: Optional[List[str]] = Depends(writer)):
        """製作貼文: for each of the owner's characters, whether its posts are made by the server (`auto`), by hand
        (`manual`) or not at all (`off`: the feed is not told of it; each person switches their own on here), how many
        could be made now (`waiting`, of the last BACK days) and the drafts: written, not up yet, the picture painted
        only when asked. The server's own token sees the characters the feed is told of (the rest are turned on in the
        back office)."""
        with db() as conn:
            cfg = config(conn)
            if mine is not None:                 # a person's characters start 手動產生 (nothing is spent till they ask), unless switched off
                new = [c for c in mine if c not in told(cfg) and c not in told(cfg, "feed_off")]
                if new:
                    put(conn, "feed_characters", set(told(cfg)) | set(new))
                    put(conn, "feed_manual", set(by_hand(cfg)) | set(new))
                    cfg = config(conn)
            hand, on, out = set(by_hand(cfg)), told(cfg), []
            for cid in (on if mine is None else sorted(mine, key=lambda c: (c not in on, c))):
                w = who_is(conn, cid)
                if cid not in on:
                    out.append({"id": cid, "name": w.get("full_name") or w.get("name"), "level": w.get("level"),
                                "class_name": CLASSES.get(w.get("class") or "", w.get("class") or ""), "mode": "off",
                                "waiting": 0, "playing": None, "drafts": [], "dropped": []})
                    continue
                drafts = [drafted(r, cfg) for r in conn.execute("SELECT * FROM feed_posts WHERE character_id=? AND state IN ('writing','draft') "
                                                           "ORDER BY started_at DESC", (cid,))]
                dropped = [{"id": r["id"], "kind_name": KINDS.get(r["kind"], r["kind"]), "title": r["title"], "started_at": r["started_at"]}
                           for r in conn.execute("SELECT id, kind, title, started_at FROM feed_posts WHERE character_id=? AND state='dropped' "
                                                 "AND started_at>=? ORDER BY started_at DESC LIMIT 20",
                                                 (cid, _z(datetime.now(timezone.utc) - timedelta(days=BACK))))]
                out.append({"id": cid, "name": w.get("full_name") or w.get("name"), "level": w.get("level"),
                            "class_name": CLASSES.get(w.get("class") or "", w.get("class") or ""), "mode": "manual" if cid in hand else "auto",
                            "waiting": waiting(conn, cid)[0], "playing": waiting(conn, cid)[1], "drafts": drafts, "dropped": dropped,
                            "tone": (styles(cfg).get(cid) or {}).get("tone") or "", "look": (styles(cfg).get(cid) or {}).get("look") or ""})
        return {"characters": out, "making": busy.locked(), "server_looks": cfg["feed_auto"] == "1",
                "every_minutes": EVERY // 60, "gap_minutes": GAP // 60, "batch": BATCH, "back_days": BACK,
                "tones": [{"id": k, "name": v[0], "how": v[1], "looks": PAIRS.get(k, [])} for k, v in TONES.items()],
                "looks": [{"id": k, "name": v[0]} for k, v in LOOKS.items()],
                "site": {"tone_id": cfg["feed_tone"] if cfg["feed_tone"] in TONES else "funny",
                         "look_id": "" if cfg["feed_image_style"].strip() else cfg["feed_look"] if cfg["feed_look"] in LOOKS else "comic",
                         "tone": TONES.get(cfg["feed_tone"], TONES["funny"])[0],
                         "look": "後台自訂" if cfg["feed_image_style"].strip() else LOOKS.get(cfg["feed_look"], LOOKS["comic"])[0]}}

    @app.put("/api/v1/feed/studio/style")
    def studio_style(body: StyleIn, mine: Optional[List[str]] = Depends(writer)):
        """A character's own ways of telling (文字風格) and painting (圖片風格): a key, random (anew for each post) or
        empty (the site's). For what is written and painted from now on; a draft takes it when written again."""
        with db() as conn:
            cfg = owned(conn, body.character_id, mine)
            got = styles(cfg)
            now = dict(got.get(body.character_id) or {})
            for key, value, known in (("tone", body.tone, TONES), ("look", body.look, LOOKS)):
                if value is None:
                    continue
                if value and value != RANDOM and value not in known:
                    raise HTTPException(422, f"no such {key}")
                if value:
                    now[key] = value
                else:
                    now.pop(key, None)
            if now:
                got[body.character_id] = now
            else:
                got.pop(body.character_id, None)
            conn.execute("INSERT INTO narration_settings (key, value) VALUES ('feed_styles', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (json.dumps(got, ensure_ascii=False),))
        return studio(mine)

    @app.put("/api/v1/feed/studio/mode")
    def studio_mode(body: ModeIn, mine: Optional[List[str]] = Depends(writer)):
        """自動: the server writes a stretch once it has ended; 手動: only 開始製作 does, text first; 不產生: the feed is
        not told of the character (its posts already up stay up). A person switches only their own characters on."""
        cid = body.character_id
        with db() as conn:
            cfg = config(conn)
            if mine is not None and cid not in mine or mine is None and not conn.execute("SELECT 1 FROM characters WHERE id=?", (cid,)).fetchone():
                raise HTTPException(404, "動態沒有替這個角色寫")
            put(conn, "feed_characters", set(told(cfg)) - {cid} | (set() if body.mode == "off" else {cid}))
            put(conn, "feed_manual", set(by_hand(cfg)) - {cid} | ({cid} if body.mode == "manual" else set()))
            put(conn, "feed_off", set(told(cfg, "feed_off")) - {cid} | ({cid} if body.mode == "off" else set()))
        counted.pop(cid, None)
        return studio(mine)

    @app.post("/api/v1/feed/studio/make")
    def studio_make(body: MakeIn, mine: Optional[List[str]] = Depends(writer)):
        """開始製作: the newest BATCH posts not yet made are gathered and written (no pictures): drafts."""
        with db() as conn:
            owned(conn, body.character_id, mine)
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "還在產生上一批貼文")
        try:
            now = datetime.now(timezone.utc)
            with db() as conn:
                ids = [i for i in (note_down(conn, body.character_id, p, now, "writing")
                                   for p in untold(conn, body.character_id, now, BACK, body.playing)[-BATCH:]) if i]
            counted.pop(body.character_id, None)
        except Exception:
            busy.release()
            raise

        def write_all() -> None:
            try:
                for post_id in ids:                  # oldest first, so each knows the ones before it
                    make(post_id, picture=False)
            finally:
                counted.pop(body.character_id, None)
                busy.release()
        later(write_all)
        return {"writing": len(ids)}

    @app.post("/api/v1/feed/studio/posts/{post_id}/write")
    def studio_write(post_id: str, body: DraftWriteIn, mine: Optional[List[str]] = Depends(writer)):
        """A draft written again, with what the owner says really happened (empty: none), in `tone` if one is given."""
        if body.tone and body.tone != RANDOM and body.tone not in TONES:
            raise HTTPException(422, "no such tone")
        text = " ".join(body.text.split())
        with db() as conn:
            r = draft_of(conn, post_id, mine)
            if r["redo"]:
                raise HTTPException(409, "這一則還在處理")
            conn.execute("UPDATE feed_posts SET note=?, redo=1, error=NULL WHERE id=?", (text or None, post_id))
        later(make, post_id, False, body.tone or None)
        return {"working": True}

    @app.put("/api/v1/feed/studio/posts/{post_id}/look")
    def studio_look(post_id: str, body: DraftLookIn, mine: Optional[List[str]] = Depends(writer)):
        """The look a draft's picture is to be painted in when it goes up (nothing is painted now); empty: its character's."""
        if body.look and body.look != RANDOM and body.look not in LOOKS:
            raise HTTPException(422, "no such look")
        with db() as conn:
            draft_of(conn, post_id, mine)
            conn.execute("UPDATE feed_posts SET look=? WHERE id=?", (body.look or None, post_id))
        return {"look": body.look or None}

    @app.post("/api/v1/feed/studio/posts/{post_id}/paint")
    def studio_paint(post_id: str, mine: Optional[List[str]] = Depends(writer)):
        """A draft's picture painted (it costs); when it is done the post is up."""
        with db() as conn:
            r = draft_of(conn, post_id, mine)
            if r["state"] != "draft" or r["redo"]:
                raise HTTPException(409, "這一則還沒寫好或還在處理")
            conn.execute("UPDATE feed_posts SET redo=1, error=NULL WHERE id=?", (post_id,))
        later(paint_draft, post_id)
        return {"working": True}

    @app.post("/api/v1/feed/studio/posts/{post_id}/publish")
    def studio_publish(post_id: str, mine: Optional[List[str]] = Depends(writer)):
        """A draft put up as it is, with no picture."""
        with db() as conn:
            r = draft_of(conn, post_id, mine)
            if r["state"] != "draft" or r["redo"]:
                raise HTTPException(409, "這一則還沒寫好或還在處理")
            now = _z(datetime.now(timezone.utc))
            conn.execute("UPDATE feed_posts SET state='ready', error=NULL, updated_at=?, ready_at=COALESCE(ready_at, ?) WHERE id=?", (now, now, post_id))
        return {"state": "ready"}

    @app.delete("/api/v1/feed/studio/posts/{post_id}")
    def studio_drop(post_id: str, mine: Optional[List[str]] = Depends(writer)):
        """捨棄: a draft not wanted is not put up and its stretch is not made again, but it is kept (dropped)
        to be brought back."""
        with db() as conn:
            r = draft_of(conn, post_id, mine)
            if r["redo"]:
                raise HTTPException(409, "這一則還在處理")
            conn.execute("UPDATE feed_posts SET state='dropped', updated_at=? WHERE id=?", (_z(datetime.now(timezone.utc)), post_id))
        return {"state": "dropped"}

    # ------------------------------------------------------------------ 附上截圖: game screenshots put with a post by its owner
    def mine_post(conn, post_id: str, mine: Optional[List[str]]):
        r = conn.execute("SELECT * FROM feed_posts WHERE id=? AND state IN ('writing','draft','ready')", (post_id,)).fetchone()
        if r is None or (mine is not None and r["character_id"] not in mine):
            raise HTTPException(404, "no such post")
        return r

    @app.get("/api/v1/feed/studio/posts/{post_id}/shots")
    def shots_for(post_id: str, mine: Optional[List[str]] = Depends(writer)):
        """The screenshots that may go with a post: the character's taken while it was played (`during`), or else the ones
        nearest to it before or after
        (SHOTS_AROUND, or a day when none was; SHOTS_NEAR at most of those); and which are with it now (`chosen`, of SHOTS_MAX)."""
        with db() as conn:
            r = mine_post(conn, post_id, mine)
            start, end = _at(r["started_at"]), _at(r["ended_at"])
            have = dbconn.has_table(conn, "screenshots")
            lo, hi = start - timedelta(minutes=15), end + timedelta(minutes=15)
            # off: how far a screenshot was taken from the play (0 while it was played)
            off = lambda x: max((lo - _at(x["taken_at"])).total_seconds(), (_at(x["taken_at"]) - hi).total_seconds(), 0)
            around = conn.execute("SELECT * FROM screenshots WHERE character_id=? AND taken_at>=? AND taken_at<=?",
                                  (r["character_id"], _z(start - SHOTS_AROUND), _z(end + SHOTS_AROUND))).fetchall() if have else []
            if have and not around:                    # none near it: the nearest of a day before or after
                around = conn.execute("SELECT * FROM screenshots WHERE character_id=? AND taken_at>=? AND taken_at<=?",
                                      (r["character_id"], _z(start - timedelta(days=1)), _z(end + timedelta(days=1)))).fetchall()
            inside = [x for x in around if off(x) == 0]
            during = {x["id"] for x in inside}
            rows = sorted(inside + sorted((x for x in around if off(x) > 0), key=off)[:SHOTS_NEAR], key=lambda x: x["taken_at"])
            chosen = [x["shot"] for x in shots_of(r)]
            frames = {x["shot"]: x.get("frame") or "none" for x in shots_of(r)}
            items = [{"id": x["id"], "taken_at": x["taken_at"], "during": x["id"] in during,
                      "side": None if x["id"] in during else ("before" if _at(x["taken_at"]) < start else "after"),
                      "thumb": f"/api/v1/feed/studio/shots/{x['id']}", "image": f"/api/v1/feed/studio/shots/{x['id']}?full=1",
                      "meta": shot_meta(conn, x) if shot_meta else {"taken_at": x["taken_at"]}}
                     for x in rows if shot_path and os.path.isfile(shot_path(x["id"]))]
        return {"items": items, "chosen": chosen, "frames": frames, "max": SHOTS_MAX}

    @app.get("/api/v1/feed/studio/shots/{shot_id}")
    def shot_image(shot_id: str, mine: Optional[List[str]] = Depends(writer), full: bool = False):
        """A screenshot of one's own characters, small (to choose from); `full`: as it was taken (to look at it closely)."""
        if not re.match(r"^[A-Za-z0-9_-]{1,80}$", shot_id) or not shot_path:
            raise HTTPException(404, "no such screenshot")
        with db() as conn:
            row = conn.execute("SELECT character_id FROM screenshots WHERE id=?", (shot_id,)).fetchone()
        order = (shot_path(shot_id), shot_path(shot_id, True)) if full else (shot_path(shot_id, True), shot_path(shot_id))
        path = next((x for x in order if os.path.isfile(x)), None)
        if row is None or (mine is not None and row["character_id"] not in mine) or path is None:
            raise HTTPException(404, "no such screenshot")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.put("/api/v1/feed/studio/posts/{post_id}/shots")
    def shots_put(post_id: str, body: ShotsIn, mine: Optional[List[str]] = Depends(writer)):
        """The screenshots that go with a post (in the order they were taken; none: taken off). Each is copied to the
        post's own pictures, so it stays when the game's screenshots are thinned out later; one taken off is deleted."""
        with db() as conn:
            r = mine_post(conn, post_id, mine)
            have = {x["shot"]: x for x in shots_of(r)}
            want = list(dict.fromkeys(body.shots))
            rows = {x["id"]: x for x in conn.execute(f"SELECT * FROM screenshots WHERE id IN ({','.join('?' * len(want))})",
                                                     want)} if want else {}
            if any(i not in have and (i not in rows or rows[i]["character_id"] != r["character_id"]) for i in want):
                raise HTTPException(404, "no such screenshot")
            out, made = [], []
            frames = body.frames or {}
            for i in want:
                if i in have:
                    x = have[i]
                    if i in frames:
                        x["frame"] = frames[i]
                    if x.get("frame", "none") != "none" and not x.get("meta") and shot_meta and i in rows:
                        x["meta"] = shot_meta(conn, rows[i])
                    out.append(x)
                    continue
                if not shot_path or not os.path.isfile(shot_path(i)):
                    raise HTTPException(404, "no such screenshot")
                x = {"shot": i, "taken_at": rows[i]["taken_at"], "file": uuid.uuid4().hex + ".jpg", "frame": frames.get(i, "none")}
                if shot_meta:
                    x["meta"] = shot_meta(conn, rows[i])
                os.makedirs(folder, exist_ok=True)
                shutil.copyfile(shot_path(i), os.path.join(folder, x["file"]))
                made.append(x["file"])
                if os.path.isfile(shot_path(i, True)):
                    x["thumb"] = uuid.uuid4().hex + ".jpg"
                    shutil.copyfile(shot_path(i, True), os.path.join(folder, x["thumb"]))
                    made.append(x["thumb"])
                out.append(x)
            out.sort(key=lambda x: x["taken_at"])
            conn.execute("UPDATE feed_posts SET shots=? WHERE id=?", (json.dumps(out) if out else None, post_id))
        for x in have.values():
            if x["shot"] not in want:
                for name in (x["file"], x.get("thumb")):
                    if name and os.path.isfile(os.path.join(folder, name)):
                        os.remove(os.path.join(folder, name))
        return {"chosen": [x["shot"] for x in out], "frames": {x["shot"]: x.get("frame") or "none" for x in out}}

    @app.post("/api/v1/feed/studio/posts/{post_id}/restore")
    def studio_restore(post_id: str, mine: Optional[List[str]] = Depends(writer)):
        """救回: a dropped draft back among the drafts, as it was (written or still to be written)."""
        with db() as conn:
            r = conn.execute("SELECT * FROM feed_posts WHERE id=? AND state='dropped'", (post_id,)).fetchone()
            if r is None:
                raise HTTPException(404, "no such dropped draft")
            owned(conn, r["character_id"], mine)
            state = "draft" if r["caption"] else "writing"
            conn.execute("UPDATE feed_posts SET state=?, updated_at=? WHERE id=?", (state, _z(datetime.now(timezone.utc)), post_id))
        return {"state": state}

    @app.get("/feed", include_in_schema=False)
    def page():
        return FileResponse(os.path.join(HERE, "feed.html"), media_type="text/html", headers={"Cache-Control": "no-cache"})

    # 加到主畫面: the feed opens from the home screen as an app of its own (no service worker; it needs the network anyway)
    MANIFEST = {"name": "冒險動態", "short_name": "冒險動態", "description": "角色自己寫的近況，圖是 AI 畫的",
                "id": "/feed", "start_url": "/feed", "scope": "/", "display": "standalone",
                "background_color": "#17140f", "theme_color": "#17140f", "lang": "zh-Hant",
                "icons": [{"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                          {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"}]}

    @app.get("/feed.webmanifest", include_in_schema=False)
    def manifest():
        return JSONResponse(MANIFEST, media_type="application/manifest+json", headers={"Cache-Control": "public, max-age=86400"})

    # ------------------------------------------------------------------ 個人頁: one's posts at a link of its own, for anyone, while it is open
    def chars_of(conn, who: str) -> List[str]:
        """The characters of a 個人頁's owner, as they are now: the person's, or every one for '*'."""
        if who == "*":
            return [r["id"] for r in conn.execute("SELECT id FROM characters ORDER BY updated_at DESC")]
        return [r["character_id"] for r in conn.execute("SELECT character_id FROM token_characters WHERE token=? ORDER BY claimed_at", (who,))]

    def page_row(conn, who: str):
        return conn.execute("SELECT * FROM feed_pages WHERE owner=?", (who,)).fetchone()

    def page_of(conn, r) -> Dict[str, Any]:
        picked = json.loads(r["characters"]) if r and r["characters"] is not None else None
        return {"open": bool(r and r["open"]), "path": f"/p/{r['slug']}" if r else None, "characters": picked}

    def choices(conn, who: str, mine: Optional[List[str]]) -> List[Dict[str, Any]]:
        ids = chars_of(conn, who) if mine is None else mine
        rows = {r["id"]: r for r in conn.execute(f"SELECT id, name, full_name, class, level FROM characters WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)}
        return [{"id": i, "name": rows[i]["full_name"] or rows[i]["name"], "class": rows[i]["class"], "level": rows[i]["level"]} for i in ids if i in rows]

    @app.get("/api/v1/feed/page")
    def my_page(mine: Optional[List[str]] = Depends(writer), who: str = Depends(owner)):
        """The owner's 個人頁: whether it is `open`, its `path` (/p/…, made the first time it is opened) and which
        `characters` it shows (null: every one, also those to come), with the ones to choose from."""
        with db() as conn:
            return {**page_of(conn, page_row(conn, who)), "choices": choices(conn, who, mine)}

    @app.put("/api/v1/feed/page")
    def set_page(body: PageIn, mine: Optional[List[str]] = Depends(writer), who: str = Depends(owner)):
        """Open or close the 個人頁, choose its characters (`every`: all of them), or give it a new link (`renew`: the old
        one stops working). Anyone with the link sees its posts while it is open; nothing of the owner's to change."""
        with db() as conn:
            r, now = page_row(conn, who), _z(datetime.now(timezone.utc))
            if r is None:
                conn.execute("INSERT INTO feed_pages (owner, slug, open, characters, created_at, updated_at) VALUES (?,?,0,NULL,?,?)",
                             (who, secrets.token_urlsafe(9), now, now))
            if body.characters is not None:
                ok = set(chars_of(conn, who) if mine is None else mine)
                if not set(body.characters) <= ok:
                    raise HTTPException(404, "no such character")
                conn.execute("UPDATE feed_pages SET characters=? WHERE owner=?", (json.dumps(body.characters), who))
            if body.every:
                conn.execute("UPDATE feed_pages SET characters=NULL WHERE owner=?", (who,))
            if body.open is not None:
                conn.execute("UPDATE feed_pages SET open=? WHERE owner=?", (int(body.open), who))
            if body.renew:
                conn.execute("UPDATE feed_pages SET slug=? WHERE owner=?", (secrets.token_urlsafe(9), who))
            conn.execute("UPDATE feed_pages SET updated_at=? WHERE owner=?", (now, who))
            return {**page_of(conn, page_row(conn, who)), "choices": choices(conn, who, mine)}

    def public(slug: str) -> List[str]:
        """The characters an open 個人頁 shows; 404 for a link that is closed, renewed or never was."""
        with db() as conn:
            r = conn.execute("SELECT * FROM feed_pages WHERE slug=? AND open=1", (slug,)).fetchone()
            if r is None:
                raise HTTPException(404, "這個個人頁沒有開放")
            have = chars_of(conn, r["owner"])
            picked = json.loads(r["characters"]) if r["characters"] is not None else None
            return have if picked is None else [c for c in have if c in set(picked)]

    PUBLIC = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}

    @app.get("/p/{slug}", include_in_schema=False)
    def public_page(slug: str):
        try:
            public(slug)
        except HTTPException:
            return HTMLResponse("<!doctype html><meta charset=utf-8><meta name=robots content=noindex><title>沒有開放</title>"
                                "<body style='font:16px sans-serif;background:#17140f;color:#ece5d8;display:grid;place-items:center;height:90vh'>"
                                "<p>這個個人頁沒有開放，或網址已經換了。</p>", status_code=404, headers=PUBLIC)
        return FileResponse(os.path.join(HERE, "feed.html"), media_type="text/html", headers=PUBLIC)

    @app.get("/api/v1/feed/public/{slug}", include_in_schema=False)
    def public_feed(slug: str, character_id: Optional[str] = None, before: Optional[str] = None, limit: int = Query(20, ge=1, le=50)):
        pic = lambda n: f"/api/v1/feed/public/{slug}/images/{n}"
        out = listing(public(slug), {}, character_id, before, limit, None, pic, public=True)
        return JSONResponse(out, headers=PUBLIC)

    @app.get("/api/v1/feed/public/{slug}/fresh", include_in_schema=False)
    def public_fresh(slug: str, character_id: Optional[str] = None, since: Optional[str] = None):
        pic = lambda n: f"/api/v1/feed/public/{slug}/images/{n}"
        return JSONResponse(fresh_of(public(slug), {}, character_id, None, since, pic, public=True), headers=PUBLIC)

    @app.get("/api/v1/feed/public/{slug}/side", include_in_schema=False)
    def public_side(slug: str, character_id: Optional[str] = None, tz: int = Query(480, ge=-720, le=840), days: int = Query(35, ge=7, le=91)):
        pic = lambda n: f"/api/v1/feed/public/{slug}/images/{n}"
        return JSONResponse(columns(public(slug), None, {}, character_id, tz, days, pic, private=False), headers=PUBLIC)

    @app.get("/api/v1/feed/public/{slug}/album", include_in_schema=False)
    def public_album(slug: str, character_id: Optional[str] = None, before: Optional[str] = None, posts: int = Query(24, ge=1, le=60)):
        pic = lambda n: f"/api/v1/feed/public/{slug}/images/{n}"
        return JSONResponse(album_of(public(slug), {}, character_id, before, posts, pic), headers=PUBLIC)

    @app.get("/api/v1/feed/public/{slug}/images/{name}", include_in_schema=False)
    def public_picture(slug: str, name: str):
        return picture_of(name, public(slug))

    # 走過的路 on a 個人頁 too: the way of a post it shows, and the zone's map under it
    @app.get("/api/v1/feed/public/{slug}/posts/{post_id}/track", include_in_schema=False)
    def public_track(slug: str, post_id: str):
        return JSONResponse(track_of(post_id, public(slug)), headers=PUBLIC)

    @app.get("/api/v1/feed/public/{slug}/maps/{map_id}", include_in_schema=False)
    def public_map(slug: str, map_id: int):
        public(slug)
        return map_file(map_id)


    # ------------------------------------------------------------------ the owner's side (local network only)
    @app.get("/admin/feed", include_in_schema=False, dependencies=only)
    def back_office():
        return FileResponse(os.path.join(HERE, "feed-admin.html"), media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/admin/feed/images/{name}", include_in_schema=False, dependencies=only)
    def any_picture(name: str):
        path = os.path.join(folder, name)
        if not FILE.match(name) or not os.path.isfile(path):
            raise HTTPException(404, "no such picture")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/v1/admin/feed", include_in_schema=False, dependencies=only)
    def overview():
        with db() as conn:
            cfg = config(conn)
            on = set(told(cfg))
            chars = [{"id": r["id"], "name": r["full_name"] or r["name"], "level": r["level"], "on": r["id"] in on}
                     for r in conn.execute("SELECT id, name, full_name, level FROM characters ORDER BY updated_at DESC")]
            posts = [{**{k: r[k] for k in ("id", "character_id", "kind", "title", "started_at", "ended_at", "state", "tries", "error", "caption")},
                      "image": f"/api/v1/admin/feed/images/{r['image']}" if r["image"] else None}
                     for r in conn.execute("SELECT * FROM feed_posts ORDER BY started_at DESC LIMIT 100")]
        return {"auto": cfg["feed_auto"] == "1", "image_model": cfg["feed_image_model"], "image_model_lite": "" if cfg["feed_image_model_lite"] == "none" else cfg["feed_image_model_lite"], "image_style": cfg["feed_image_style"],
                "tone": cfg["feed_tone"] if cfg["feed_tone"] in TONES else "funny", "look": cfg["feed_look"] if cfg["feed_look"] in LOOKS else "comic",
                "tones": [{"id": k, "name": v[0], "how": v[1]} for k, v in TONES.items()],
                "looks": [{"id": k, "name": v[0], "how": v[1]} for k, v in LOOKS.items()],
                "writer": {"model": cfg["llm_model"], "key": bool(cfg["llm_key"])}, "characters": chars, "posts": posts,
                "running": busy.locked(), **state}

    @app.put("/api/v1/admin/feed", include_in_schema=False, dependencies=only)
    def settings(body: SettingsIn):
        with db() as conn:
            def keep(key: str, value: str) -> None:
                conn.execute("INSERT INTO narration_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            if body.characters is not None:
                known = {r["id"] for r in conn.execute("SELECT id FROM characters")}
                if set(body.characters) - known:
                    raise HTTPException(404, "no such character")
                keep("feed_characters", json.dumps(sorted(set(body.characters))))
            if body.auto is not None:
                keep("feed_auto", "1" if body.auto else "0")
            if body.image_model is not None:
                keep("feed_image_model", body.image_model.strip())
            if body.image_model_lite is not None:
                keep("feed_image_model_lite", body.image_model_lite.strip() or "none")
            if body.tone is not None:
                if body.tone not in TONES:
                    raise HTTPException(422, "no such tone")
                keep("feed_tone", body.tone)
            if body.look is not None:
                if body.look not in LOOKS:
                    raise HTTPException(422, "no such look")
                keep("feed_look", body.look)
            if body.image_style is not None:
                keep("feed_image_style", body.image_style.strip())
        return overview()

    @app.post("/api/v1/admin/feed/run", include_in_schema=False, dependencies=only)
    def run(days: float = Query(DAYS, gt=0, le=60), wait: bool = False, again: bool = False):
        """Look now, `days` back (the way to tell older stretches). Answers at once unless `wait`. `again`: what
        was told of those days is forgotten first (not what the owner took off), so it is cut, counted, written
        and painted anew: the way to have a change of the rules, the tone or the look reach old posts."""
        if busy.locked():
            raise HTTPException(409, "還在產生上一批貼文")
        if again:
            with db() as conn:
                since = _z(datetime.now(timezone.utc) - timedelta(days=days))
                gone = conn.execute("SELECT id, image FROM feed_posts WHERE state NOT IN ('hidden','dropped') AND ended_at>=?", (since,)).fetchall()
                conn.execute("DELETE FROM feed_posts WHERE state NOT IN ('hidden','dropped') AND ended_at>=?", (since,))
            for r in gone:
                if r["image"]:
                    try:
                        os.remove(os.path.join(folder, r["image"]))
                    except OSError:
                        pass
        if wait:
            return tick(days=days)
        threading.Thread(target=lambda: tick(days=days), daemon=True).start()
        return {"started": True}

    @app.post("/api/v1/admin/feed/posts/{post_id}/redo", include_in_schema=False, dependencies=only)
    def redo(post_id: str):
        """Write and paint a post again from the same facts (made at the next look, or by `run`)."""
        with db() as conn:
            if not conn.execute("UPDATE feed_posts SET state='pending', tries=0, error=NULL WHERE id=?", (post_id,)).rowcount:
                raise HTTPException(404, "no such post")
        return {"state": "pending"}

    @app.delete("/api/v1/admin/feed/posts/{post_id}", include_in_schema=False, dependencies=only)
    def hide(post_id: str):
        """Take a post off the feed. Its stretch stays noted, so it is not told again."""
        with db() as conn:
            row = conn.execute("SELECT image FROM feed_posts WHERE id=?", (post_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "no such post")
            conn.execute("UPDATE feed_posts SET state='hidden', image=NULL WHERE id=?", (post_id,))
        if row["image"]:
            try:
                os.remove(os.path.join(folder, row["image"]))
            except OSError:
                pass
        return {"state": "hidden"}

    return tick
