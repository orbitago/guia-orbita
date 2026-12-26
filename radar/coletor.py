"""Coletor do Radar de drops: lê a API pública ThemeParks.wiki a cada 5 minutos,
guarda só as mudanças de cada dia e calcula os drops do Lightning Lane.
Uso: python coletor.py PASTA_DADOS [minutos]   (0 minutos = uma leitura só)"""
import json, os, re, subprocess, sys, time, unicodedata, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
PASSO, ABRE, FECHA = 5, 5 * 60 + 45, 24 * 60   # minutos do dia em Orlando
JANELA_DIAS = 30
API = 'https://api.themeparks.wiki/v1/entity/%s/live'
PARQUES = {'mk': '75ea578a-adc8-4116-a54d-dccb60765ef9', 'ep': '47f90d2c-e191-4239-a466-5892ef59a88b',
           'hs': '288747d1-8b4f-4a64-867e-ea7c9b27bad8', 'ak': '1c84a229-8862-4648-9c71-378ddd2c7693'}
# trecho do nome -> id usado na página
IDS = {'mk': {'tiana': 'tiana', 'seven dwarfs': '7dmt', 'big thunder': 'btmrr', 'tron': 'tron', 'peter pan': 'peter',
              'space mountain': 'space', 'jungle cruise': 'jungle', 'jingle cruise': 'jungle', 'haunted mansion': 'haunted',
              'pirates of': 'pirates', 'buzz lightyear': 'buzz', 'winnie the pooh': 'pooh', 'under the sea': 'mermaid',
              'small world': 'small', 'dumbo': 'dumbo', 'speedway': 'speedway', 'barnstormer': 'barn', 'tea party': 'teacups',
              'magic carpets': 'carpets', 'philharmagic': 'philhar', 'laugh floor': 'laugh'},
       'ep': {'test track': 'test', 'guardians': 'gotg', 'soarin': 'soarin', 'remy': 'remy', 'frozen': 'frozen',
              'mission space': 'mission', 'spaceship earth': 'sse', 'living with the land': 'land', 'seas with nemo': 'nemo',
              'turtle talk': 'turtle', 'figment': 'figment', 'short film': 'pixar'},
       'hs': {'rise of the resistance': 'rise', 'slinky': 'slinky', 'toy story mania': 'tsm', 'tower of terror': 'tot',
              'smugglers run': 'falcon', 'roller coaster': 'rnrc', 'runaway railway': 'mmrr', 'saucers': 'saucers',
              'star tours': 'startours'},
       'ak': {'flight of passage': 'fop', 'everest': 'everest', 'kilimanjaro': 'safari', 'kali river': 'kali',
              'navi river': 'navi', 'zootopia': 'zoo'}}


def limpa(s):
    s = unicodedata.normalize('NFD', s).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]', '', s)).strip()


def ident(parque, nome):
    n = limpa(nome)
    for trecho, i in IDS[parque].items():
        if trecho in n:
            return i, False
    return parque + '-' + n.replace(' ', '-'), True


def valor(fila, dia):
    """Minuto do dia do retorno; -1 esgotado; -2 sem informação para hoje."""
    q = fila.get('RETURN_TIME') or fila.get('PAID_RETURN_TIME')
    if not q:
        return None
    if q.get('state') in ('FINISHED', 'TEMP_FULL'):
        return -1
    ini = q.get('returnStart') or ''
    if q.get('state') == 'AVAILABLE' and ini[:10] == dia:
        return int(ini[11:13]) * 60 + int(ini[14:16])
    return -2


def baixa(parque):
    r = urllib.request.Request(API % PARQUES[parque], headers={'User-Agent': 'radar-drops-orbita (github.com/orbitago/guia-orbita)'})
    with urllib.request.urlopen(r, timeout=25) as f:
        return json.load(f)['liveData']


def grava(caminho, obj):
    tmp = caminho + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, caminho)


def abre(caminho, padrao):
    return json.load(open(caminho)) if os.path.exists(caminho) else padrao


def registra(d, parque, itens, m):
    """Soma uma leitura ao dia. Devolve a situação atual de cada atração."""
    atual = {}
    for a in itens:
        v = valor(a.get('queue') or {}, d['dia'])
        if v is None:
            continue
        i, novo = ident(parque, a['name'])
        if i in atual and atual[i][2] == 'OPERATING':   # duas entradas para a mesma atração
            continue
        espera = ((a['queue'].get('STANDBY') or {}).get('waitTime'))
        atual[i] = [v, espera, a.get('status')]
        if novo:
            d['extras'][i] = [parque, a['name'], 'S' if 'PAID_RETURN_TIME' in a['queue'] else 'M']
    for i, (v, _, _) in atual.items():
        s = d['rides'].setdefault(i, [])
        if not s or s[-1][1] != v:
            s.append([m, v])
    d['leituras'].setdefault(parque, []).append(m)
    return atual


def drops(serie, leituras):
    """Drop = voltou após 10+ min esgotada, ou o retorno adiantou 60+ min e o ganho
    ainda aparece na leitura seguinte (um cancelamento avulso some em minutos).
    Cada item: [minuto, retorno, 1 voltou | 0 adiantou, minutos que durou, 1 se ainda aberta]."""
    def durou(m, limite):
        """Até esgotar de novo ou, se só adiantou, até o retorno voltar ao que era antes."""
        for t, w in serie:
            if t > m and (w < 0 or w >= limite):
                return [t - m, 0]
        return [leituras[-1] - m, 1]
    out = []
    for (m0, v0), (m, v) in zip(serie, serie[1:]):
        antes = [x for x in leituras if x < m]
        if v < 0 or not antes or m - antes[-1] > 20:   # sem leitura logo antes: horário incerto
            continue
        if v0 == -1 and m - m0 >= 10:
            out.append([m, v, 1, *durou(m, 9999)])
        elif v0 >= 0 and v0 - v >= 60:
            prox = next((x for x in leituras if x > m), None)
            if prox and 0 <= [w for t, w in serie if t <= prox][-1] <= v0 - 30:
                out.append([m, v, 0, *durou(m, v0 - 15)])
    return out


def horarios(por_dia, cobertura):
    """Agrupa os drops por horário (±7 min) e mede em que parte dos dias cada um saiu.
    Cada item: [minuto, dias com drop, dias medidos, duração mediana em minutos]."""
    resta = [(dia, x[0]) for dia, xs in por_dia.items() for x in xs]
    out = []
    while resta:
        def dias(c):
            return {d for d, m in resta if abs(m - c) <= 7}
        c = max({m for _, m in resta}, key=lambda c: (len(dias(c)), sum(abs(m - c) <= 2 for _, m in resta), -c))
        ds = dias(c)
        base = [d for d, ls in cobertura.items() if any(c - 20 <= x < c - 7 for x in ls) and any(c + 3 <= x <= c + 20 for x in ls)]
        n, de = len(ds & set(base)), len(base)
        if n >= 3 and n / de >= .3:
            tempos = sorted(max(x[3] for x in por_dia[d] if abs(x[0] - c) <= 7) for d in ds & set(base))
            out.append([c, n, de, tempos[n // 2]])
        resta = [(d, m) for d, m in resta if abs(m - c) > 7]
        if len(ds) < 3:
            break
    return sorted(out)


def resumo(pasta, hoje, agora, leitura):
    nomes = sorted(f for f in os.listdir(pasta) if re.fullmatch(r'\d{4}-\d\d-\d\d\.json', f))[-JANELA_DIAS:]
    ds = [abre(os.path.join(pasta, f), None) for f in nomes]
    par = {i: p for p, t in IDS.items() for i in t.values()}
    extras = {}
    for d in ds:
        extras.update(d['extras'])
    par.update({i: x[0] for i, x in extras.items()})
    rides = {}
    for i in sorted({i for d in ds for i in d['rides']}):
        por, cob = {}, {}
        for d in ds:
            if i in d['rides']:
                ls = d['leituras'].get(par[i], [])
                por[d['dia']], cob[d['dia']] = drops(d['rides'][i], ls), ls
        # a taxa usa só dias encerrados, para o dia de hoje não contar como falha
        ant = {k: v for k, v in por.items() if k != hoje}
        rides[i] = {'dias': len(ant), 'horas': horarios(ant, {k: v for k, v in cob.items() if k != hoje}), 'hoje': por.get(hoje, []),
                    'com': sum(1 for v in ant.values() if v)}
    return {'hoje': hoje, 'leitura': leitura, 'agora': agora, 'dias': [d['dia'] for d in ds], 'extras': extras, 'rides': rides}


def ciclo(pasta, agora_dt=None, fonte=baixa):
    t = agora_dt or datetime.now(ET)
    dia, m = t.strftime('%Y-%m-%d'), t.hour * 60 + t.minute
    arq = os.path.join(pasta, dia + '.json')
    d = abre(arq, {'dia': dia, 'leituras': {}, 'rides': {}, 'extras': {}})
    velho = abre(os.path.join(pasta, 'resumo.json'), {})
    mesmo = velho.get('hoje') == dia
    agora, leitura = (velho['agora'], velho['leitura']) if mesmo else ({}, {})
    ok = 0
    for p in PARQUES:
        try:
            agora.update(registra(d, p, fonte(p), m))
            leitura[p] = m
            ok += 1
        except Exception as e:
            print(f'{p}: falhou ({type(e).__name__}: {e})', flush=True)
    if ok:
        grava(arq, d)
        grava(os.path.join(pasta, 'resumo.json'), resumo(pasta, dia, agora, leitura))
    print(f'{dia} {t:%H:%M} ET: {ok} de 4 parques', flush=True)
    return ok


def envia(pasta):
    g = lambda *a: subprocess.run(['git', '-C', pasta, *a], check=False)
    g('add', '-A')
    if g('diff', '--cached', '--quiet').returncode:
        g('commit', '-qm', 'leitura')
    if g('push', '-q', 'origin', 'HEAD:dados').returncode:
        print('envio falhou; tenta de novo na próxima leitura', flush=True)
        return False
    return True


if __name__ == '__main__':
    pasta, dura = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 0
    fim, leu, salvo = time.time() + dura * 60, 0, True
    while True:
        t = datetime.now(ET)
        if not ABRE <= t.hour * 60 + t.minute < FECHA:
            print('Fora do horário dos parques.')
            break
        ok = ciclo(pasta)
        leu += ok
        if dura and ok:
            salvo = envia(pasta)
        espera = PASSO * 60 - time.time() % (PASSO * 60)
        if time.time() + espera > fim:
            if not leu or not salvo:
                sys.exit('Nenhuma leitura salva: veja as mensagens acima.')
            break
        time.sleep(espera)
