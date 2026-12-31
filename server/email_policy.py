#!/usr/bin/env python3
"""OpenCELST 邮箱策略与归一化引擎（纯标准库，零外部依赖）。

职责：
  * 语法校验（validate_email_syntax）：用于已有绑定账号登录、找回密码、解绑、注销，不锁死历史老账号
  * 归一化主邮箱（canonicalize_email）：纯函数、幂等，用于一邮箱一号判重、查找、黑名单与限流
  * 注册/绑定准入策略（check_email_policy）：拦截 +/% 别名、Yahoo - 别名、临时/转发中继邮箱、
    QQ/网易/新浪/Outlook 别名以及免费公共二级/动态子域名
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterable
from typing import Any, Optional

EMAIL_SYNTAX_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,180}\.[A-Za-z]{2,24}$")
_QQ_NUMERIC_RE = re.compile(r"^[1-9]\d{4,10}$")
_CN_MOBILE_RE = re.compile(r"^1[3-9]\d{9}$")
_NETEASE_M_MOBILE_RE = re.compile(r"^m(1[3-9]\d{9})$")
_OUTLOOK_PROXY_LOCAL_RE = re.compile(r"^outlook_[0-9a-f]{10,}$")

# ---------------------------------------------------------------------------
# 主流邮箱同源域名集合
# ---------------------------------------------------------------------------

GMAIL_DOMAINS: frozenset[str] = frozenset({"gmail.com", "googlemail.com"})

OUTLOOK_DOMAINS: frozenset[str] = frozenset(
    {
        # 核心通用域
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "windowslive.com",
        "passport.com",
        "passport.net",
        # 区域 outlook.*
        "outlook.cn",
        "outlook.jp",
        "outlook.co.uk",
        "outlook.de",
        "outlook.fr",
        "outlook.es",
        "outlook.it",
        "outlook.com.au",
        "outlook.com.br",
        "outlook.sg",
        "outlook.hk",
        "outlook.kr",
        "outlook.in",
        "outlook.ca",
        "outlook.com.tw",
        "outlook.tw",
        "outlook.com.hk",
        "outlook.sa",
        "outlook.at",
        "outlook.be",
        "outlook.cl",
        "outlook.cz",
        "outlook.dk",
        "outlook.gr",
        "outlook.hu",
        "outlook.id",
        "outlook.ie",
        "outlook.il",
        "outlook.lv",
        "outlook.my",
        "outlook.nl",
        "outlook.nz",
        "outlook.ph",
        "outlook.pt",
        "outlook.sk",
        "outlook.th",
        "outlook.vn",
        "outlook.co.th",
        "outlook.co.id",
        "outlook.co.il",
        "outlook.com.ar",
        "outlook.com.pe",
        "outlook.com.tr",
        "outlook.com.vn",
        # 区域 hotmail.*
        "hotmail.co.uk",
        "hotmail.fr",
        "hotmail.de",
        "hotmail.it",
        "hotmail.es",
        "hotmail.cn",
        "hotmail.com.hk",
        "hotmail.com.tw",
        "hotmail.jp",
        "hotmail.co.jp",
        "hotmail.ca",
        "hotmail.com.au",
        "hotmail.com.br",
        "hotmail.sg",
        "hotmail.nl",
        "hotmail.be",
        "hotmail.se",
        "hotmail.ch",
        "hotmail.co.th",
        "hotmail.co.id",
        "hotmail.co.in",
        "hotmail.co.kr",
        "hotmail.co.nz",
        "hotmail.co.za",
        "hotmail.com.ar",
        "hotmail.com.mx",
        "hotmail.com.tr",
        "hotmail.dk",
        "hotmail.fi",
        "hotmail.gr",
        "hotmail.hu",
        "hotmail.no",
        "hotmail.ph",
        "hotmail.ru",
        # 区域 live.*
        "live.cn",
        "live.co.uk",
        "live.fr",
        "live.de",
        "live.jp",
        "live.com.au",
        "live.hk",
        "live.tw",
        "live.ca",
        "live.it",
        "live.nl",
        "live.ru",
        "live.se",
        "live.sg",
        "live.com.my",
        "live.com.sg",
        "live.com.mx",
        "live.com.hk",
        "live.com.tw",
        "live.co.kr",
        "live.co.za",
        "live.at",
        "live.be",
        "live.cl",
        "live.com.ar",
        "live.com.pt",
        "live.dk",
        "live.ie",
        "live.in",
        "live.no",
    }
)

QQ_DOMAINS: frozenset[str] = frozenset({"qq.com", "vip.qq.com", "foxmail.com"})
QQ_BLOCKED_ALIAS_DOMAINS: frozenset[str] = frozenset({"foxmail.com", "vip.qq.com"})

NETEASE_DOMAINS: frozenset[str] = frozenset(
    {"163.com", "126.com", "yeah.net", "188.com", "netease.com", "vip.163.com", "vip.126.com"}
)
NETEASE_BLOCKED_ALIAS_DOMAINS: frozenset[str] = frozenset({"vip.163.com", "vip.126.com"})

ICLOUD_DOMAINS: frozenset[str] = frozenset({"icloud.com", "me.com", "mac.com"})

PROTON_DOMAINS: frozenset[str] = frozenset({"proton.me", "protonmail.com", "protonmail.ch", "pm.me"})

YANDEX_DOMAINS: frozenset[str] = frozenset(
    {"yandex.com", "yandex.ru", "yandex.ua", "yandex.by", "yandex.kz", "ya.ru"}
)

YAHOO_DOMAINS: frozenset[str] = frozenset(
    {
        "yahoo.com",
        "ymail.com",
        "rocketmail.com",
        "yahoo.co.jp",
        "yahoo.co.uk",
        "yahoo.com.hk",
        "yahoo.com.tw",
        "yahoo.cn",
        "yahoo.com.cn",
    }
)

SINA_DOMAINS: frozenset[str] = frozenset(
    {"sina.com", "sina.cn", "sina.com.cn", "vip.sina.com", "vip.sina.com.cn"}
)
SINA_BLOCKED_ALIAS_DOMAINS: frozenset[str] = frozenset({"vip.sina.com", "vip.sina.com.cn"})

# 常见国家/地区公共二级域名后缀（允许 sld.com.cn 共 3 段，禁止再往上挂子域名）
PUBLIC_TWO_LEVEL_TLDS: frozenset[str] = frozenset(
    {
        "com.cn",
        "net.cn",
        "org.cn",
        "edu.cn",
        "gov.cn",
        "ac.cn",
        "co.uk",
        "org.uk",
        "ac.uk",
        "co.jp",
        "ne.jp",
        "or.jp",
        "com.hk",
        "edu.hk",
        "com.tw",
        "edu.tw",
        "com.au",
        "edu.au",
        "com.sg",
        "com.my",
        "co.kr",
        "com.br",
        "co.th",
        "co.id",
        "co.il",
        "co.in",
        "co.nz",
        "co.za",
        "com.ar",
        "com.mx",
        "com.pe",
        "com.pt",
        "com.tr",
        "com.vn",
    }
)

# 免费公共二级/动态子域名后缀（常被用于批量注册）
BLOCKED_FREE_SUBDOMAIN_SUFFIXES: tuple[str, ...] = (
    "eu.org",
    "us.kg",
    "dpdns.org",
    "pp.ua",
    "cloudns.ch",
    "ddns.net",
    "duckdns.org",
    "dynu.net",
    "hopto.org",
    "zapto.org",
    "free.nf",
    "rf.gd",
    "relay.firefox.com",
    "rr.nu",
    "mooo.com",
    "servehttp.com",
    "sytes.net",
    "myftp.org",
    "no-ip.org",
    "no-ip.biz",
    "bounceme.net",
    "gg.gg",
)

# 常见一次性/临时/隐私转发中继邮箱域名（250+）
DISPOSABLE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        # 原有域名（全部保留）
        "10minutemail.com",
        "10minutemail.net",
        "20minutemail.com",
        "guerrillamail.com",
        "guerrillamail.net",
        "guerrillamail.org",
        "mailinator.com",
        "maildrop.cc",
        "temp-mail.org",
        "tempmail.com",
        "tempmail.plus",
        "tempmailo.com",
        "throwawaymail.com",
        "trashmail.com",
        "yopmail.com",
        "yopmail.fr",
        "sharklasers.com",
        "grr.la",
        "getnada.com",
        "mohmal.com",
        "dispostable.com",
        "fakeinbox.com",
        "burnermail.io",
        "mytemp.email",
        "snapmail.cc",
        "mailnesia.com",
        "mintemail.com",
        "emailondeck.com",
        "bccto.me",
        "linshi-email.com",
        "chacuo.net",
        "027168.com",
        "simplelogin.com",
        "simplelogin.co",
        "anonaddy.com",
        "addy.io",
        "mozmail.com",
        "duck.com",
        # 10minutemail / 20minutemail / 30minutemail 全系
        "10minutemail.org",
        "10minutemail.de",
        "10minutemail.co.uk",
        "10minutemail.co.za",
        "10minutemail.be",
        "10minutemail.cf",
        "10minutemail.ga",
        "10minutemail.gq",
        "10minutemail.ml",
        "10minutemail.nl",
        "10minutemail.ru",
        "10minutemail.us",
        "10minemail.com",
        "10mail.org",
        "10mail.tk",
        "20minutemail.it",
        "20email.eu",
        "30minutemail.com",
        "60minutemail.com",
        # Guerrilla Mail / Sharklasers 全系
        "guerrillamail.biz",
        "guerrillamail.de",
        "guerrillamail.info",
        "guerrillamailblock.com",
        "pokemail.net",
        "spam4.me",
        "bccto.com",
        # Temp-mail / TempMail / TmpMail / Tmailor / TempInbox 全系
        "temp-mail.io",
        "temp-mail.ru",
        "temp-mail.de",
        "temp-mail.com",
        "tempmail.net",
        "tempmail.org",
        "tempmail.io",
        "tempmail.de",
        "tempmail.dev",
        "tempmail.email",
        "tempmail.ninja",
        "tempmail.us",
        "tempmail.altmails.com",
        "tempmailaddress.com",
        "tempail.com",
        "tempinbox.com",
        "tempinbox.co.uk",
        "tempr.email",
        "tmpmail.org",
        "tmpmail.net",
        "tmail.ws",
        "tmailor.com",
        "tmails.net",
        "tmpbox.net",
        "tmpeml.com",
        "tmpmailtor.com",
        "tempemail.net",
        "tempemail.co.za",
        "tempemail.biz",
        "tempemails.io",
        "tempomail.fr",
        "temptami.com",
        "temp-inbox.com",
        # YOPmail 全系
        "yopmail.net",
        "yopmail.org",
        "yopmail.gq",
        "yopmail.info",
        "cool.fr.nf",
        "jetable.fr.nf",
        "courriel.fr.nf",
        "moncourrier.fr.nf",
        "monemail.fr.nf",
        "monmail.fr.nf",
        "hide.biz.st",
        "mymail.infos.st",
        # Mailinator / Maildrop / Mail.tm / Mail.gw / Mailsac / Mailslurp
        "mailinator.net",
        "mailinator.org",
        "mailinator.us",
        "mailinator2.com",
        "sogetthis.com",
        "spamherelots.com",
        "thisisnotmyrealemail.com",
        "tradermail.info",
        "suremail.info",
        "veryrealemail.com",
        "binkmail.com",
        "bobmail.info",
        "chammy.info",
        "devnullmail.com",
        "letthemeatspam.com",
        "mailinater.com",
        "mailmetrash.com",
        "mail.tm",
        "mail.gw",
        "mail.td",
        "mailsac.com",
        "mailslurp.com",
        "mailslurp.biz",
        "mailpoof.com",
        "mailcatch.com",
        "mailnull.com",
        "mailtothis.com",
        "mailscrap.com",
        "mailseal.de",
        "mailtemp.info",
        "mailtemp.net",
        "mail-temp.com",
        "mail-temporaire.fr",
        "mail-temporaire.com",
        "mailtrix.net",
        "mailforspam.com",
        "mailfreeonline.com",
        "maildx.com",
        "mailhazard.com",
        "mailhazard.us",
        "mailmoat.com",
        "mailnator.com",
        "mailpick.biz",
        "mailproxsy.com",
        "mailquack.com",
        "mailrock.biz",
        "mailshell.com",
        "mailsiphon.com",
        "mailzilla.com",
        # 1secmail 全系
        "1secmail.com",
        "1secmail.org",
        "1secmail.net",
        "esiix.com",
        "wwjmp.com",
        "xojxe.com",
        "yoggm.com",
        "dcctb.com",
        "laafd.com",
        "txcct.com",
        "vjuum.com",
        "rteet.com",
        "dpptd.com",
        # Trashmail / Throwaway / Burner / FakeInbox / FakeMail / Dispostable / Discard / SpamGourmet
        "trashmail.net",
        "trashmail.org",
        "trashmail.me",
        "trashmail.at",
        "trashmail.de",
        "trashmail.io",
        "trashmail.ws",
        "trash-mail.com",
        "trash-mail.at",
        "trash-mail.de",
        "trashmailer.com",
        "trashemail.de",
        "trashymail.com",
        "trashymail.net",
        "rcpt.at",
        "kurzepost.de",
        "objectmail.com",
        "proxymail.eu",
        "wegwerfmail.de",
        "wegwerfmail.net",
        "wegwerfmail.org",
        "wegwerfemail.de",
        "throwaway.email",
        "throwawayemailaddress.com",
        "throwam.com",
        "throwmail.com",
        "burnermail.com",
        "burneremail.io",
        "fakemail.net",
        "fakemail.fr",
        "fakemailgenerator.com",
        "fake-mail.net",
        "fakedisposable.com",
        "discard.email",
        "discardmail.com",
        "discardmail.de",
        "spambog.com",
        "spambog.de",
        "spambog.ru",
        "spamgourmet.com",
        "spamgourmet.net",
        "spamgourmet.org",
        "spambox.us",
        "spamex.com",
        "spamfree24.org",
        "spamfree24.de",
        "spamfree24.info",
        "spamfree24.net",
        "spamhole.com",
        "spamify.com",
        "spamoff.de",
        "spamspot.com",
        "spamavert.com",
        # Dropmail / Moakt / Inboxes / Internxt / Mailto.plus / Fex* / Emailfake / Generator.email / FakeNameGenerator
        "dropmail.me",
        "emltmp.com",
        "emlpro.com",
        "emlhub.com",
        "moakt.com",
        "moakt.cc",
        "moakt.co",
        "moakt.ws",
        "tmail.com",
        "inboxes.com",
        "internxt.com",
        "mailto.plus",
        "fexpost.com",
        "fexbox.org",
        "rover.info",
        "inpwa.com",
        "intopwa.com",
        "tofeat.com",
        "chitthi.in",
        "emailfake.com",
        "generator.email",
        "email-temp.com",
        "emailtemp.net",
        "emailtemporario.com.br",
        "emailthe.net",
        "emailto.de",
        "emailwarden.com",
        "emailxfer.com",
        "armyspy.com",
        "cuvox.de",
        "dayrep.com",
        "einrot.com",
        "fleckens.hu",
        "gustr.com",
        "jourrapide.com",
        "rhyta.com",
        "superrito.com",
        "teleworm.us",
        "nada.email",
        "nada.ltd",
        "getairmail.com",
        "inboxkitten.com",
        "inboxbear.com",
        "inboxalias.com",
        "mytrashmail.com",
        "meltmail.com",
        "nwldx.com",
        "oneoffemail.com",
        "oneoffmail.com",
        "pookmail.com",
        "quickinbox.com",
        "receiveee.com",
        "safetymail.info",
        "selfdestructingmail.com",
        "sendspamhere.com",
        "shieldedmail.com",
        "sneakemail.com",
        "soodonims.com",
        "spam.la",
        "spammotel.com",
        "spamwc.de",
        "supermailer.jp",
        "teleosaurs.xyz",
        "thankyou2010.com",
        "tittbit.in",
        "trbvm.com",
        "trbvn.com",
        "twinmail.de",
        "uggsrock.com",
        "upliftnow.com",
        "uplipht.com",
        "venompen.com",
        "wh4f.org",
        "willselfdestruct.com",
        "wuzup.net",
        "wuzupmail.net",
        "xagloo.com",
        "zoemail.org",
        "zoemail.com",
        "mail.ru.nf",
        "mvrht.com",
        "mvrht.net",
        "nwytg.net",
        "pokemail.info",
        "putthisinyourspamdatabase.com",
        "smailpro.com",
        "tempcloud.site",
        "tempm.com",
        "tempymail.com",
        "crazymailing.com",
        "deadaddress.com",
        "despam.it",
        "disposableaddress.com",
        "disposableemailaddresses.com",
        "disposableinbox.com",
        "disposeamail.com",
        "disposemail.com",
        "dodgeit.com",
        "dodgit.com",
        "dontreg.com",
        "dontsendmespam.de",
        "e4ward.com",
        "easytrashmail.com",
        "filzmail.com",
        "fixmail.tk",
        "flyspam.com",
        "frapmail.com",
        "garliclife.com",
        "getonemail.com",
        "getonemail.net",
        "gishpuppy.com",
        "great-host.in",
        "greensloth.com",
        "haltospam.com",
        "hatespam.org",
        "hidemail.de",
        "hotpop.com",
        "ieatspam.eu",
        "ieatspam.info",
        "ihateyoualot.info",
        "imails.info",
        "incognitomail.com",
        "incognitomail.net",
        "incognitomail.org",
        "instant-mail.de",
        "jetable.com",
        "jetable.net",
        "jetable.org",
        "kasmail.com",
        "kaspop.com",
        "keepmymail.com",
        "killmail.com",
        "killmail.net",
        "klzlk.com",
        "lhsdv.com",
        "lookugly.com",
        "lopl.co.cc",
        "lr78.com",
        "mailexpire.com",
        "mailin8r.com",
        "mailinator.gq",
        "mailismagic.com",
        "mailmate.com",
        "mailme.ir",
        "mailme.lv",
        "mailme24.com",
        "mailslite.com",
        "mbx.cc",
        "meinspamschutz.de",
        "mfsa.ru",
        "moburl.com",
        "monumentmail.com",
        "mt2009.com",
        "mt2014.com",
        "mycard.net.ua",
        "mypartyclip.de",
        "myphantomemail.com",
        "myspaceinc.com",
        "neomailbox.com",
        "nervmich.net",
        "nervtmich.net",
        "netmails.com",
        "netmails.net",
        "neverbox.com",
        "no-spam.ws",
        "nobulk.com",
        "noclickemail.com",
        "nogmailspam.info",
        "nomail.xl.cx",
        "nomail2me.com",
        "nomorespamemails.com",
        "nospam.ze.tc",
        "nospam4.us",
        "nospamfor.us",
        "nospamthanks.info",
        "notmailinator.com",
        "nowmymail.com",
        "nurfuerspam.de",
        "onewaymail.com",
        "otherinbox.com",
        "owlpic.com",
        "plexolan.de",
        "politikerclub.de",
        "privacy.net",
        "punkass.com",
        "qq.my",
        "recode.me",
        "recursor.net",
        "regbypass.com",
        "rppkn.com",
        "rtrtr.com",
        "s0ny.net",
        "safe-mail.net",
        "saynotospams.com",
        "schafmail.de",
        "selfdestructingmail.org",
        "sharedmailbox.org",
        "shiftmail.com",
        "shitmail.me",
        "shortmail.net",
        "sibmail.com",
        "slaskpost.se",
        "smellfear.com",
        "snakemail.com",
        "sofimail.com",
        "sofort-mail.de",
        "sogetthis.info",
        "solvemail.info",
        "spaml.com",
        "spaml.de",
        "spamslicer.com",
        "spamstack.net",
        "spamthis.co.uk",
        "spamthisplease.com",
        "spamtroll.net",
        "speed.1s.fr",
        "stuffmail.de",
        "supergreatmail.com",
        "superstachel.de",
        "suremail.com",
        "tagyourself.com",
        "teewars.org",
        "tempalias.com",
        "tempemail.com",
        "tempemail.org",
        "tempomail.org",
        "temporaryemail.net",
        "temporaryforwarding.com",
        "temporaryinbox.com",
        "temporarymailaddress.com",
        "thanksnospam.info",
        "thisisnotmyrealemail.net",
        "thismail.net",
        "tmail.io",
        "trash2009.com",
        "trash2010.com",
        "trash2011.com",
        "turual.com",
        "uroid.com",
        "us.af",
        "valemail.net",
        "veryday.ch",
        "viditag.com",
        "viewcastmedia.com",
        "viewcastmedia.net",
        "viewcastmedia.org",
        "vpn.st",
        "wasteland.rfc822.org",
        "webm4il.info",
        "wegwerfadresse.de",
        "wegwerfmail.info",
        "wilemail.com",
        "willhackforfood.biz",
        "winemaven.info",
        "wronghead.com",
        "xemaps.com",
        "xents.com",
        "xmaily.com",
        "xoxy.net",
        "yep.it",
        "yogamaven.com",
        "yuurok.com",
        "zehnminuten.de",
        "zehnminutenmail.de",
        "zippymail.info",
        "zoaxe.com",
        # 国内常见临时邮箱
        "linshiyouxiang.net",
        "linshiyou.com",
        "24mail.chacuo.net",
        "m.kuku.lu",
        "kuku.lu",
        "bccto.me",
        "rootfest.net",
        "uu100.com",
        "mail.bccto.me",
        "chacuo.cc",
        "b.shixiaobai.com",
        "yousmail.com",
        "snapmail.cc",
        "linshi.email",
        "linshimail.com",
        # 隐私转发 / 别名中继域名
        "privaterelay.appleid.com",
        "simplelogin.fr",
        "simplelogin.io",
        "slmail.me",
        "slmails.com",
        "aleeas.com",
        "passmail.net",
        "passmail.com",
        "passinbox.com",
        "passfwd.com",
        "8alias.com",
        "8shield.net",
        "dralias.com",
        "silomails.com",
        "anonaddy.me",
        "relay.firefox.com",
        "33mail.com",
        "cloaked.id",
        "ironvest.com",
        "abine.com",
        "erine.email",
        "forwardemail.net",
        "spamgourmet.com",
    }
)

# 针对常见临时邮箱品牌关键词的 SLD 匹配，防止换新后缀（如 tempmail.xyz / 10minutemail.io / linshiyou.cn）绕过
DISPOSABLE_SLD_KEYWORDS: tuple[str, ...] = (
    "tempmail",
    "temp-mail",
    "10minutemail",
    "20minutemail",
    "30minutemail",
    "throwawaymail",
    "trashmail",
    "trash-mail",
    "guerrillamail",
    "guerillamail",
    "mailinator",
    "yopmail",
    "burnermail",
    "disposablemail",
    "disposableemail",
    "fakemail",
    "fakeinbox",
    "linshi-email",
    "linshiyou",
    "1secmail",
    "wegwerfmail",
    "wegwerfemail",
    "spamgourmet",
    "simplelogin",
    "anonaddy",
    "mozmail",
)


class EmailPolicyError(ValueError):
    """邮箱语法或反滥用策略拒绝异常（附带结构化 code 与 field）。"""

    def __init__(self, message: str, *, code: str = "invalid_email", field: str = "email") -> None:
        super().__init__(message)
        self.code = code
        self.field = field


def _normalize_domain_set(domains: Optional[Iterable[str]]) -> set[str]:
    if not domains:
        return set()
    out: set[str] = set()
    for raw in domains:
        clean = str(raw or "").strip().lower().strip(".")
        if clean:
            out.add(clean)
    return out


def _domain_matches_set(domain: str, domain_set: set[str]) -> bool:
    d = str(domain or "").strip().lower().strip(".")
    if not d or not domain_set:
        return False
    parts = d.split(".")
    for i in range(len(parts) - 1):
        candidate = ".".join(parts[i:])
        if candidate in domain_set:
            return True
    return d in domain_set


def _extra_disposable_domains() -> set[str]:
    raw = os.environ.get("EXTRA_DISPOSABLE_EMAIL_DOMAINS", "")
    if not raw.strip():
        return set()
    return {
        part.strip().lower().lstrip(".")
        for part in re.split(r"[\s,;]+", raw)
        if part.strip()
    }


def _extra_allowed_email_domains() -> set[str]:
    raw = os.environ.get("EXTRA_ALLOWED_EMAIL_DOMAINS", "")
    if not raw.strip():
        return set()
    return {
        part.strip().lower().lstrip(".")
        for part in re.split(r"[\s,;]+", raw)
        if part.strip()
    }


def _extract_registrable_sld(domain: str) -> str:
    labels = [lbl for lbl in domain.split(".") if lbl]
    if len(labels) < 2:
        return domain
    last_two = ".".join(labels[-2:])
    if last_two in PUBLIC_TWO_LEVEL_TLDS and len(labels) >= 3:
        return labels[-3]
    return labels[-2]


def is_disposable_email_domain(
    domain: str,
    *,
    allowed_domains: Optional[Iterable[str]] = None,
    extra_blocked_domains: Optional[Iterable[str]] = None,
) -> bool:
    """判断域名是否为一次性/临时/隐私转发中继邮箱域名（支持白名单优先、父后缀与 SLD 关键词）。"""
    d = str(domain or "").strip().lower().strip(".")
    if not d:
        return False
    allow_set = _extra_allowed_email_domains() | _normalize_domain_set(allowed_domains)
    if _domain_matches_set(d, allow_set):
        return False
    extra = _extra_disposable_domains() | _normalize_domain_set(extra_blocked_domains)
    # 精确匹配与父后缀匹配（覆盖 sub.mailinator.com / 24mail.chacuo.net 等）
    parts = d.split(".")
    for i in range(len(parts) - 1):
        candidate = ".".join(parts[i:])
        if candidate in DISPOSABLE_EMAIL_DOMAINS or candidate in extra:
            return True
    # SLD 关键词防新后缀绕过（仅匹配可注册主标签，避免误伤无关子域名或正常域名）
    sld = _extract_registrable_sld(d)
    for kw in DISPOSABLE_SLD_KEYWORDS:
        if kw in sld:
            return True
    return False


def validate_email_syntax(raw: Any) -> str:
    """基础语法校验（用于已有账号登录、找回密码、解绑、注销，不锁死历史老账号）。"""
    em = str(raw or "").strip().lower()
    if not em or len(em) > 120 or not EMAIL_SYNTAX_RE.match(em):
        raise EmailPolicyError("请输入有效的邮箱地址", code="invalid_email")
    local, domain = em.rsplit("@", 1)
    if local.startswith(".") or local.endswith(".") or ".." in local:
        raise EmailPolicyError("请输入有效的邮箱地址", code="invalid_email")
    labels = domain.split(".")
    if any((not lbl or lbl.startswith("-") or lbl.endswith("-")) for lbl in labels):
        raise EmailPolicyError("请输入有效的邮箱地址", code="invalid_email")
    return em


def canonicalize_email(raw: Any) -> str:
    """计算邮箱归一化主地址（纯函数、幂等）。

    规则：
      * 统一 strip + lower
      * 全局剥离 + 子地址（user+tag@domain → user@domain）
      * Gmail / googlemail.com：统一域名 gmail.com 并移除本地部分所有点号
      * Outlook / Hotmail / Live / MSN 及其区域域：统一域名 outlook.com
      * QQ / vip.qq.com / foxmail.com：统一域名 qq.com
      * 网易 163 / 126 / yeah.net / 188.com / netease.com / vip.163.com / vip.126.com：
        统一域名 163.com；若为 m1[3-9]xxxxxxxxx 手机别名则归一为纯 11 位手机号
      * iCloud / me.com / mac.com：统一域名 icloud.com
      * Proton：统一域名 proton.me 并移除 . - _
      * Yandex：统一域名 yandex.com 并将 - 转为 .
      * Yahoo：剥离 - 一次性前缀别名（base-keyword@yahoo.* → base@yahoo.*）
      * Sina：统一域名 sina.com
    """
    em = str(raw or "").strip().lower()
    if not em or "@" not in em:
        return em
    local, domain = em.rsplit("@", 1)
    domain = domain.strip(".")

    # 1. 全局剥离 + 子地址
    if "+" in local:
        local = local.split("+", 1)[0]

    # 2. 运营商专项归一
    if domain in GMAIL_DOMAINS:
        domain = "gmail.com"
        local = local.replace(".", "")
    elif domain in OUTLOOK_DOMAINS:
        domain = "outlook.com"
    elif domain in QQ_DOMAINS:
        domain = "qq.com"
    elif domain in NETEASE_DOMAINS:
        domain = "163.com"
        m_mob = _NETEASE_M_MOBILE_RE.match(local)
        if m_mob:
            local = m_mob.group(1)
    elif domain in ICLOUD_DOMAINS:
        domain = "icloud.com"
    elif domain in PROTON_DOMAINS:
        domain = "proton.me"
        local = re.sub(r"[.\-_]", "", local)
    elif domain in YANDEX_DOMAINS:
        domain = "yandex.com"
        local = local.replace("-", ".")
    elif domain in YAHOO_DOMAINS:
        if "-" in local:
            local = local.split("-", 1)[0]
    elif domain in SINA_DOMAINS:
        domain = "sina.com"

    return f"{local}@{domain}"


def check_email_policy(
    raw: Any,
    *,
    whitelisted_email: bool = False,
    allowed_domains: Optional[Iterable[str]] = None,
    blocked_domains: Optional[Iterable[str]] = None,
) -> tuple[str, str]:
    """严格校验注册/绑定邮箱，返回 (小写投递邮箱, 归一化主邮箱)。支持邮箱/域名白名单优先放行。"""
    em = validate_email_syntax(raw)
    if whitelisted_email:
        return em, canonicalize_email(em)
    local, domain = em.rsplit("@", 1)

    allow_set = _extra_allowed_email_domains() | _normalize_domain_set(allowed_domains)
    block_set = _normalize_domain_set(blocked_domains)
    domain_whitelisted = _domain_matches_set(domain, allow_set)

    if not domain_whitelisted:
        # 1. 全局禁止 + 与 % 别名（邮箱级白名单已在上方放行，域名白名单同样优先）
        if "+" in local or "%" in local:
            raise EmailPolicyError(
                "不支持使用带 + 或 % 别名的批量/衍生邮箱，请使用个人主邮箱",
                code="unsupported_email_alias",
                field="email",
            )
        # 1.5 自定义邮箱域名黑名单
        if _domain_matches_set(domain, block_set):
            raise EmailPolicyError(
                "该邮箱域名已被限制使用，请更换常用个人主邮箱",
                code="email_domain_blacklisted",
                field="email",
            )

        # 2. 一次性/临时/隐私转发中继邮箱
        if is_disposable_email_domain(domain, allowed_domains=allow_set, extra_blocked_domains=block_set):
            raise EmailPolicyError(
                "不支持使用临时、一次性或转发别名邮箱，请更换常用个人主邮箱",
                code="disposable_email",
                field="email",
            )

        # 3. 运营商专项别名拦截
        if domain in QQ_BLOCKED_ALIAS_DOMAINS:
            raise EmailPolicyError(
                "QQ 邮箱请使用纯数字 QQ 号主邮箱（如 123456789@qq.com），不支持英文、手机号、Foxmail 或 VIP 别名邮箱",
                code="unsupported_email_alias",
                field="email",
            )
        if domain == "qq.com":
            if not _QQ_NUMERIC_RE.match(local) or _CN_MOBILE_RE.match(local):
                raise EmailPolicyError(
                    "QQ 邮箱请使用纯数字 QQ 号主邮箱（如 123456789@qq.com），不支持英文、手机号、Foxmail 或 VIP 别名邮箱",
                    code="unsupported_email_alias",
                    field="email",
                )
        if domain in NETEASE_BLOCKED_ALIAS_DOMAINS:
            raise EmailPolicyError(
                "网易邮箱请使用主域名邮箱（如 163.com、126.com、yeah.net），不支持 VIP 别名邮箱",
                code="unsupported_email_alias",
                field="email",
            )
        if domain in SINA_BLOCKED_ALIAS_DOMAINS:
            raise EmailPolicyError(
                "新浪邮箱请使用主域名邮箱（如 sina.com、sina.cn），不支持 VIP 别名邮箱",
                code="unsupported_email_alias",
                field="email",
            )
        if domain in OUTLOOK_DOMAINS and _OUTLOOK_PROXY_LOCAL_RE.match(local):
            raise EmailPolicyError(
                "不支持使用 Outlook 自动生成的代理别名邮箱，请使用个人主邮箱",
                code="unsupported_email_alias",
                field="email",
            )
        if domain in YAHOO_DOMAINS and "-" in local:
            raise EmailPolicyError(
                "不支持使用带 - 别名的 Yahoo 一次性衍生邮箱，请使用个人主邮箱",
                code="unsupported_email_alias",
                field="email",
            )

        # 4. 免费公共二级/动态子域名后缀
        for blocked_suffix in BLOCKED_FREE_SUBDOMAIN_SUFFIXES:
            if domain == blocked_suffix or domain.endswith("." + blocked_suffix):
                raise EmailPolicyError(
                    "不支持子域名/二级域名邮箱及批量邮箱，请使用个人常用主域名邮箱",
                    code="unsupported_email_domain",
                    field="email",
                )

        # 5. 通用子域名段数限制
        labels = domain.split(".")
        last_two = ".".join(labels[-2:]) if len(labels) >= 2 else ""
        max_labels = 3 if last_two in PUBLIC_TWO_LEVEL_TLDS else 2
        if len(labels) > max_labels:
            raise EmailPolicyError(
                "不支持子域名/二级域名邮箱及批量邮箱，请使用个人常用主域名邮箱",
                code="unsupported_email_domain",
                field="email",
            )

    return em, canonicalize_email(em)
