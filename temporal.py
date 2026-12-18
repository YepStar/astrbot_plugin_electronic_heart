"""Cold Moon local overlay clock and narrow daypart correction."""

import re
from datetime import timedelta


def chinese_number(value):
    digits = "零一二三四五六七八九"
    tens, units = divmod(value, 10)
    if not tens:
        return digits[units]
    return (digits[tens] if tens > 1 else "") + "十" + (digits[units] if units else "")


def spoken_clock(hour, minute, daypart=""):
    if not daypart:
        if hour < 5:
            daypart = "凌晨"
        elif hour < 10:
            daypart = "早上"
        elif hour < 12:
            daypart = "上午"
        elif hour < 13:
            daypart = "中午"
        elif hour < 18:
            daypart = "下午"
        else:
            daypart = "晚上"
    hour12 = hour % 12 or 12
    label = daypart + ("两" if hour12 == 2 else chinese_number(hour12)) + "点"
    if minute == 30:
        return label + "半"
    if minute:
        return label + ("零" if minute < 10 else "") + chinese_number(minute) + "分"
    return label


def clock_context(now):
    minute = now.hour * 60 + now.minute
    label = "凌晨" if minute < 300 else "清晨" if minute < 450 else "早上" if minute < 630 else "上午后段" if minute < 705 else "中午" if minute < 810 else "下午" if minute < 1050 else "傍晚" if minute < 1170 else "晚上" if minute < 1350 else "深夜"
    return (f"真实当前时间：{now.strftime('%Y-%m-%d %H:%M:%S %z')}，时区 {now.tzinfo}，周{'一二三四五六日'[now.weekday()]}，{label}。\n"
            "当前时间以此轮时钟和时区为准；Asia/Shanghai 即北京时间（UTC+08:00），江苏无锡同样适用。\n"
            "不能把旧消息、日程、人格场景中的时间当成现在；上午后段及午后不说‘一大早/大早上’。引用、回忆和约定的时刻须与现在区分；没问时间不必报时。")


def repair_daypart(text, now):
    """Narrow deterministic correction; preserve historic, future and quoted sentences."""
    if not isinstance(text, str):
        return text
    minute = now.hour * 60 + now.minute
    def fix(match):
        sentence = match.group()
        if re.search(r"昨天|明天|前天|后天|昨晚|明早|上次|那天|记得|回忆|每天|平时|通常|一般|如果|假如|比如|例如|说过|[‘’“”「」\"]", sentence):
            return sentence
        if not 300 <= minute < 630:
            sentence = re.sub(r"(?:一?大早上?|一大清早|一大早)", "这会儿", sentence)
            if not 300 <= minute < 660:
                sentence = re.sub(r"(?<![\u4e00-\u9fff])(?:早安|早上好)(?![\u4e00-\u9fff])", "你好", sentence)
        return sentence
    return re.sub(r"[^。！？!?\n]+", fix, text)


def routine_exception(item, now, calendar=None):
    """Use the actual holiday calendar; ordinary weekends are not statutory holidays."""
    sleep = item.get('activity') == '睡觉'
    night_date = (now - timedelta(days=1)).date() if sleep and now.hour < 5 else now.date()
    if item.get('exclude_friday_night') and sleep and night_date.weekday() == 4 and (now.hour >= 18 or now.hour < 5):
        return '周五晚上（延续至次日凌晨），不套用固定就寝时间'
    if item.get('exclude_cn_holidays'):
        if calendar is None:
            try:
                import chinese_calendar as calendar
            except ImportError:
                return '法定节假日日历不可用，先不据此作息推断或催促'
        try:
            dates = {now.date(), night_date} if sleep else {now.date()}
            for day in dates:
                holiday, name = calendar.get_holiday_detail(day)
                if holiday and name:
                    return '法定节假日，不套用固定作息'
        except (ValueError, NotImplementedError):
            return '此日期的法定节假日安排尚未收录，先不据此作息推断或催促'
    return ''

def calendar_context(now):
    """Offer calendar facts only when the installed calendar can resolve them."""
    parts = []
    try:
        import chinese_calendar
        holiday, name = chinese_calendar.get_holiday_detail(now.date())
        if holiday and name:
            parts.append("法定节假日：" + str(name))
        elif chinese_calendar.is_workday(now.date()):
            parts.append("日历标记为工作日或调休补班日")
    except (ImportError, ValueError, NotImplementedError):
        pass
    try:
        from lunarcalendar import Converter, Solar
        lunar = Converter.Solar2Lunar(Solar(now.year, now.month, now.day))
        parts.append(f"农历{'闰' if lunar.isleap else ''}{lunar.month}月{lunar.day}日")
    except (ImportError, ValueError, OverflowError):
        pass
    return "；".join(parts)
