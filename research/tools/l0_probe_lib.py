import re, time
import xml.etree.ElementTree as ET
import requests
BASE="https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
NS={"s":"http://s3.amazonaws.com/doc/2006-03-01/"}
S=requests.Session(); S.headers["User-Agent"]="research-job"
def ls(prefix, delim='/'):
    keys, pre, marker = [], [], ''
    while True:
        url = f'{BASE}?prefix={prefix}' + (f'&delimiter={delim}' if delim else '') + (f'&marker={marker}' if marker else '')
        for a in range(4):
            try:
                r = S.get(url, timeout=30); r.raise_for_status(); break
            except Exception:
                time.sleep(2 * (a + 1))
        else:
            raise RuntimeError(url)
        root = ET.fromstring(r.content)
        keys += [k.find('s:Key', NS).text for k in root.findall('s:Contents', NS)]
        pre += [p.find('s:Prefix', NS).text for p in root.findall('s:CommonPrefixes', NS)]
        if root.find('s:IsTruncated', NS).text != 'true': break
        nx = root.find('s:NextMarker', NS)
        marker = nx.text if nx is not None else (keys[-1] if keys else pre[-1])
        time.sleep(0.15)
    return keys, pre
def months(keys):
    m = sorted(re.search(r'-(\d{4}-\d{2})\.zip$', k).group(1) for k in keys if re.search(r'-(\d{4}-\d{2})\.zip$', k))
    return m
def days(keys):
    return sorted(re.search(r'-(\d{4}-\d{2}-\d{2})\.zip$', k).group(1) for k in keys if re.search(r'-(\d{4}-\d{2}-\d{2})\.zip$', k))
