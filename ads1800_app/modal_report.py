"""Self-contained, printable modal report; figures use saved identification data."""
from datetime import datetime
from html import escape
from io import StringIO
from pathlib import Path
import os
import tempfile

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_svg import FigureCanvasSVG


def number(value, digits=5):
    return f'{value:.{digits}g}' if value is not None and np.isfinite(value) else 'Não disponível'


def table(headers, rows):
    def cells(values, tag):
        return ''.join(f'<{tag}>{escape(str(v))}</{tag}>' for v in values)
    return '<table><thead><tr>'+cells(headers, 'th')+'</tr></thead><tbody>'+''.join(
        '<tr>'+cells(row, 'td')+'</tr>' for row in rows)+'</tbody></table>'


def svg(figure):
    stream = StringIO()
    FigureCanvasSVG(figure).print_svg(stream)
    content = stream.getvalue()
    return content[content.index('<svg'):]


def date_label(value):
    if not value:
        return 'Não informado'
    try:
        return datetime.fromisoformat(value).strftime('%d/%m/%Y %H:%M:%S %z')
    except (ValueError, TypeError):
        return str(value)


STABILITY_COLORS = {'novo': '#64748b', 'frequencia': '#2563eb', 'frequencia_amortecimento': '#ea580c', 'estavel': '#16a34a'}
STABILITY_LABELS = {'novo': 'Novo', 'frequencia': 'f estável', 'frequencia_amortecimento': 'f e ζ estáveis',
                    'estavel': 'f, ζ e MAC estáveis'}


class Sections:
    """Numbered h2 headings, so optional sections never leave gaps."""
    def __init__(self):
        self.count = 0

    def __call__(self, title):
        self.count += 1
        return f'<h2>{self.count}. {escape(title)}</h2>'


def mac_figure(modes, matrix):
    labels = [f"M{i+1}\n{m['frequency_hz']:.4g} Hz" for i, m in enumerate(modes)]
    size = min(8, 2.5+.7*len(modes))
    fig = Figure(figsize=(size+1.2, size), layout='constrained')
    ax = fig.subplots()
    image = ax.imshow(matrix, vmin=0, vmax=1, cmap='Blues')
    ax.set_xticks(range(len(modes)), labels, fontsize=8)
    ax.set_yticks(range(len(modes)), labels, fontsize=8)
    if len(modes) <= 12:
        for i in range(len(modes)):
            for j in range(len(modes)):
                value = matrix[i, j]
                ax.text(j, i, '—' if not np.isfinite(value) else f'{value:.2f}', ha='center', va='center', fontsize=8,
                        color='white' if np.isfinite(value) and value > .55 else '#0f172a')
    fig.colorbar(image, ax=ax, shrink=.8, label='MAC')
    ax.set_title('Matriz MAC (auto-MAC das formas identificadas)')
    return fig


def stabilization_figure(result):
    fig = Figure(figsize=(9, 4.5), layout='constrained')
    ax = fig.subplots()
    seen = set()
    for row in result['stabilization']['orders']:
        for mode in row['modes']:
            kind = mode['stability']
            ax.scatter(mode['frequency_hz'], row['order'], s=14, color=STABILITY_COLORS.get(kind, '#64748b'),
                       label=None if kind in seen else STABILITY_LABELS.get(kind, kind))
            seen.add(kind)
    for m in result['modes']:
        ax.axvline(m['frequency_hz'], color='#9333ea', linestyle='--', alpha=.6)
    ax.set(xlabel='Frequência natural [Hz]', ylabel='Ordem dinâmica', xlim=(result['settings']['fmin'], result['settings']['fmax']),
           title='Diagrama de estabilização (LSCF); tracejado = modos selecionados')
    ax.legend(fontsize=8, loc='upper right')
    ax.grid(alpha=.2)
    return fig


def generate_report(session, result, path, identification='MISO', reference=0):
    if not result or not result['modes']:
        raise ValueError('Calcule e selecione pelo menos um modo antes de gerar o relatório.')
    c = session.config
    now = datetime.now().astimezone()
    sensor_names = [s['name'] for s in c.sensors]
    used_sources = {s['file'] for s in result.get('source_records', [])}
    used_points = set(result.get('shape_point_ids', result['point_ids']))
    reference_label = 'Todos os acelerômetros' if identification == 'MIMO' else sensor_names[reference]
    heading = Sections()
    from ads1800_app.modal_post import mac_matrix, mac_pairs, mode_complexity, average_frf_magnitude, coherence_summary
    sections = ['<h1>Relatório de análise modal por impacto</h1>',
        '<p>Roving hammer · estrutura plana · força e acelerações normais ao plano XY.</p>',
        heading('Dados do ensaio'), table(['Campo', 'Valor'], [
            ['Ensaio', session.directory.name], ['Pasta de origem', str(session.directory)],
            ['Execução — início (fuso registrado)', date_label(session.metadata.get('acquisition_started_at'))],
            ['Criação/importação da sessão', date_label(session.metadata.get('session_created_at'))],
            ['Relatório gerado em', date_label(now.isoformat())],
            ['Temperatura ambiente no início [°C]', 'Não informado' if c.ambient_temperature_c is None else number(c.ambient_temperature_c)],
            ['Equipamento/origem', session.metadata.get('mode', 'Não informado')],
            ['Arquivo importado', session.metadata.get('source', 'Não se aplica')],
            ['Identificação', identification], ['Referência', reference_label],
            ['Pontos excluídos pelo usuário', ', '.join(result.get('excluded_points') or []) or 'Nenhum'],
            ['Método', result['method']], ['Biblioteca', str(result.get('library', 'Método interno'))],
            ['Batidas utilizadas no ajuste', len(used_sources)],
            ['Amostragem [Hz]', number(c.sample_rate)], ['Duração por captura [s]', number(c.duration)],
            ['Pré-trigger [s]', number(c.pretrigger)], ['Trigger atual [N]', number(c.threshold)],
            ['Polaridade', c.polarity], ['Janela de força / resposta — ensaio', f'{c.force_window} / {c.response_window}'],
            ['Passa-banda — ensaio', f'{c.low_cut:g}–{c.high_cut:g} Hz' if c.bandpass_enabled else 'Desativado'],
            *([['Tratamento do pós-processamento (sinais brutos)', '; '.join([
                f"passa-banda {t['low_cut_hz']:g}–{t['high_cut_hz']:g} Hz" if t['bandpass_enabled'] else 'sem passa-banda',
                f"força: {t['force_window']}" + (f" (alfa {t['force_taper_alpha']:g})" if t['force_window'] == 'Tukey adaptativa' else ''),
                f"resposta: {t['response_window']}", f"estimador: {t.get('estimator', 'H1')}"])]] if (t := result.get('treatment')) else []),
            ['Faixa do ajuste [Hz]', f"{result['settings']['fmin']:g}–{result['settings']['fmax']:g}"],
            ['Resolução espectral [Hz]', number(result['frequency_resolution_hz'])],
            ['Exponencial comum — resíduo final', number(result['settings']['exponential_end'])],
            ['Coerência mínima configurada', number(result['settings']['min_coherence'])],
            ['Mínimo de batidas por ponto', result['settings']['min_hits']],
        ]), heading('Geometria e pontos'),
        '<p>Coordenadas XY em metros. Os graus de liberdade medidos são em Z. Posições dos sensores não representam apoios.</p>',
        table(['Ponto de impacto', 'X [m]', 'Y [m]', 'Usado no ajuste', 'Aceitas / rejeitadas / desabilitadas / pendentes'],
              [[name, number(x), number(y), 'Sim' if name in used_points else 'Não',
                ' / '.join(str(sum(r['point'] == name and r['status'] == state for r in session.records))
                           for state in ['aceita', 'rejeitada', 'desabilitada', 'pendente'])] for name, x, y in c.points]),
        table(['Acelerômetro', 'Canal', 'X [m]', 'Y [m]', 'Fator SI', 'Usado no ajuste'],
              [[s['name'], s['channel']+1, *map(number, s['position']), number(s['factor']),
                'Sim' if identification == 'MIMO' or i == reference else 'Não'] for i, s in enumerate(c.sensors)]),
        table(['Vértice do contorno', 'X [m]', 'Y [m]'], [[i, number(x), number(y)] for i, (x, y) in enumerate(c.outline, 1)])]
    fig = Figure(figsize=(8, 4), layout='constrained')
    ax = fig.subplots()
    outline = np.asarray([*c.outline, c.outline[0]])
    ax.plot(outline[:, 0], outline[:, 1], color='gray')
    for name, x, y in c.points:
        ax.plot(x, y, 'o', color='#2563eb')
        ax.annotate(name, (x, y), xytext=(5, 6), textcoords='offset points')
    for s in c.sensors:
        x, y = s['position']
        ax.plot(x, y, 'x', color='#16a34a', markersize=10)
        ax.annotate(s['name'], (x, y), xytext=(5, -12), textcoords='offset points')
    ax.set(xlabel='X [m]', ylabel='Y [m]', title='Pontos de impacto (azul) e acelerômetros (verde)')
    ax.set_aspect('equal', adjustable='datalim')
    ax.grid(alpha=.2)
    complexity = [mode_complexity(m) for m in result['modes']]
    sections += [svg(fig), heading('Frequências naturais e amortecimentos'),
        table(['Modo', 'Natural [Hz]', 'Amortecida [Hz]', 'Amortecimento ζ [%]', 'MPC', 'MPD [°]', 'Alertas'],
              [[i, number(m['frequency_hz']), number(m['damped_frequency_hz']), number(100*m['damping_ratio']),
                number(k['mpc'], 3), number(k['mpd_deg'], 3), '; '.join(m['warnings']) or 'Sem alertas específicos']
               for i, (m, k) in enumerate(zip(result['modes'], complexity), 1)]),
        '<p>MPC (colinearidade de fase) = 1 e MPD (desvio médio de fase) = 0° indicam modo real, com todos os pontos '
        'em fase ou em oposição. MPC baixo ou MPD alto indicam modo complexo: amortecimento não proporcional, '
        'modos próximos ou ruído.</p>']
    matrix = mac_matrix(result['modes'])
    pairs = mac_pairs(matrix, .9)
    sections += [heading('Matriz MAC'),
        '<p>MAC entre as formas modais identificadas (1 = mesma forma, 0 = ortogonais), calculado com a forma complexa '
        'nos pontos comuns a todos os modos. Valores altos fora da diagonal indicam modos pouco distinguíveis com a '
        'malha medida: malha espacial insuficiente, modo duplicado ou polo espúrio.</p>', svg(mac_figure(result['modes'], matrix)),
        '<p>'+('Nenhum par fora da diagonal com MAC ≥ 0,90.' if not pairs else
               'Pares com MAC ≥ 0,90: '+escape('; '.join(f'M{i+1} × M{j+1} = {v:.3f}' for i, j, v in pairs))+
               '. Confira se são modos distintos.')+'</p>']
    if result.get('stabilization'):
        sections += [heading('Diagrama de estabilização'),
                     '<p>Polos identificados por ordem do modelo LSCF (sdypy-EMA). Modos físicos tendem a formar colunas '
                     'estáveis; os modos selecionados para o resultado estão tracejados.</p>', svg(stabilization_figure(result))]
    sections += [heading('Coerência e qualidade do ajuste'),
        '<p>Estatísticas sobre bins finitos na faixa analisada, sem esconder os valores abaixo do limite de coerência. '
        'Nos modos, usa-se o bin mais próximo da frequência natural. Com uma só batida, a coerência não está disponível.</p>']
    f = np.asarray(result['frequency'])
    band = (f >= result['settings']['fmin']) & (f <= result['settings']['fmax'])
    rows, modal_coherences = [], []
    for label, coherence in zip(result['point_ids'], result['coherence']):
        valid = coherence[band & np.isfinite(coherence)]
        rows.append([label, number(valid.min() if len(valid) else None), number(valid.mean() if len(valid) else None),
                     number(100*result['relative_fit_error'][label] if result['relative_fit_error'][label] is not None else None)])
        for i, mode in enumerate(result['modes'], 1):
            nearest = np.argmin(abs(f-mode['frequency_hz']))
            modal_coherences.append([label, i, number(mode['frequency_hz']), number(f[nearest]), number(coherence[nearest])])
    sections.append(table(['FRF', 'Coerência mínima', 'Coerência média', 'Erro FRF [%]'], rows))
    sections.append(table(['FRF', 'Modo', 'Natural [Hz]', 'Bin avaliado [Hz]', 'Coerência'], modal_coherences))
    for start in range(0, len(result['point_ids']), 6):
        fig = Figure(figsize=(9, 3.5), layout='constrained')
        ax = fig.subplots()
        for i in range(start, min(start+6, len(result['point_ids']))):
            ax.plot(f[band], result['coherence'][i, band], label=result['point_ids'][i])
        for m in result['modes']:
            ax.axvline(m['frequency_hz'], color='#9333ea', linestyle='--', alpha=.5)
        ax.set(xlabel='Frequência [Hz]', ylabel='Coerência γ²', ylim=(0, 1.05),
               xlim=(result['settings']['fmin'], result['settings']['fmax']))
        ax.legend(fontsize=8)
        ax.grid(alpha=.2)
        sections.append(svg(fig))
    measured, _ = average_frf_magnitude(result['measured'][:, band])
    fitted, _ = average_frf_magnitude(result['fitted'][:, band])
    _, mean_coherence = coherence_summary(f, result['coherence'], result['point_ids'], [0]*len(result['point_ids']),
                                          result['settings']['fmin'], result['settings']['fmax'],
                                          result['settings'].get('min_coherence', .9))
    fig = Figure(figsize=(9, 5.5), layout='constrained')
    top, bottom = fig.subplots(2, 1, sharex=True, height_ratios=(2, 1))
    with np.errstate(divide='ignore'):
        top.plot(f[band], 20*np.log10(measured), label='Medida (média de |H|)')
        top.plot(f[band], 20*np.log10(fitted), '--', label='Ajustada (média de |H|)')
    bottom.plot(f[band], mean_coherence[band], color='#16a34a')
    for m in result['modes']:
        for ax in (top, bottom):
            ax.axvline(m['frequency_hz'], color='#9333ea', linestyle='--', alpha=.5)
    top.set(ylabel='|H| [dB ref. 1 (m/s²)/N]', title=f"Média das {len(result['point_ids'])} FRFs (indicador de modos)")
    bottom.set(xlabel='Frequência [Hz]', ylabel='Coerência média', ylim=(0, 1.05),
               xlim=(result['settings']['fmin'], result['settings']['fmax']))
    bottom.axhline(result['settings'].get('min_coherence', .9), color='#ea580c', linestyle=':', alpha=.8)
    top.legend(fontsize=8)
    for ax in (top, bottom):
        ax.grid(alpha=.2)
    sections += ['<p>Média dos módulos de todas as FRFs: todos os modos aparecem como picos, pois a média complexa '
                 'cancelaria modos com sinais opostos entre pontos. Não é uma FRF física. Picos sem modo marcado indicam '
                 'modos não identificados; a coerência média mostra onde as medições são menos confiáveis.</p>', svg(fig)]
    sections += [heading('Formas modais e coordenadas'),
                 '<p>Formas relativas, sem normalização por massa. Z modal é adimensional, não deslocamento em metros. '
                 'As figuras mostram a parte real (fase 0°); as tabelas preservam a forma complexa. '
                 'Pontos sem estimativa não são tratados como deslocamento zero. No MIMO, entradas e saídas têm escalas próprias.</p>']
    for i, mode in enumerate(result['modes'], 1):
        sections.append(f'<section class="mode"><h3>Modo {i} — {mode["frequency_hz"]:.5g} Hz · ζ = {100*mode["damping_ratio"]:.5g}%</h3>')
        fig = Figure(figsize=(8, 4.5), layout='constrained')
        ax = fig.add_subplot(projection='3d')
        ax.plot(outline[:, 0], outline[:, 1], np.zeros(len(outline)), color='gray', alpha=.5)
        mode_rows = []
        for name, x, y in c.points:
            real = mode['shape'].get(name)
            imag = mode.get('shape_imag', {}).get(name, 0) if real is not None else None
            mode_rows.append([name, number(x), number(y), number(real), number(imag),
                              number(abs(complex(real, imag)) if real is not None else None)])
            if real is not None:
                ax.plot([x, x], [y, y], [0, real], color='#2563eb')
                ax.scatter([x], [y], [real], color='#2563eb')
                ax.text(x, y, real, name)
        ax.set(xlabel='X [m]', ylabel='Y [m]', zlabel='Z modal relativo (real)', zlim=(-1.1, 1.1))
        sections += [svg(fig), table(['Impacto', 'X [m]', 'Y [m]', 'Z real', 'Z imaginário', '|Z|'], mode_rows)]
        if mode.get('output_shape'):
            sections.append(table(['Acelerômetro', 'X [m]', 'Y [m]', 'Z real (saída)', 'Z imaginário (saída)'],
                [[s['name'], *map(number, s['position']), number(mode['output_shape'].get(s['name'])),
                  number(mode['output_shape_imag'].get(s['name']))] for s in c.sensors]))
            sections.append(f'<p>Erro da aproximação de posto 1 dos resíduos: {100*mode["residue_rank_one_error"]:.3g}%.</p>')
        sections.append('</section>')
    statistics = []
    for name, *_ in c.points:
        records = [r for r in session.records if r['point'] == name]
        states = {k: sum(1 for r in records if r['status'] == k) for k in ('aceita', 'rejeitada', 'desabilitada', 'pendente')}
        peaks = [r['peak_N'] for r in records if r['status'] == 'aceita']
        contacts = [r['contact']['contact_ms'] for r in records if r['status'] == 'aceita' and r.get('contact')]
        statistics.append([name, states['aceita'], states['rejeitada'], states['desabilitada'], states['pendente'],
                           number(np.mean(peaks) if peaks else None, 4),
                           number(100*np.std(peaks)/np.mean(peaks) if len(peaks) > 1 and np.mean(peaks) else None, 3),
                           number(np.mean(contacts) if contacts else None, 3)])
    sections += [heading('Batidas por ponto'),
        table(['Ponto', 'Aceitas', 'Rejeitadas', 'Desabilitadas', 'Pendentes', 'Pico médio [N]', 'Variação do pico [%]',
               'Contato médio [ms]'], statistics),
        '<p>Variação do pico = desvio-padrão/média das batidas aceitas. O contato só é medido com a janela Tukey adaptativa.</p>']
    history = session.metadata.get('processing_changes', [])
    deleted = session.metadata.get('deleted_captures', [])
    if history or deleted:
        sections.append(heading('Histórico de tratamento e exclusões'))
        if history:
            keys = sorted({k for change in history for k in change['after'] if change['before'].get(k) != change['after'][k]})
            sections.append(table(['Alterado em', *keys],
                [[date_label(change['changed_at']), *[f"{change['before'].get(k)} → {change['after'].get(k)}"
                                                      if change['before'].get(k) != change['after'].get(k) else '—' for k in keys]]
                 for change in history]))
        if deleted:
            sections.append(f'<p>{len(deleted)} batida(s) excluída(s) do ensaio; os arquivos estão na subpasta excluidas/.</p>')
    sections += [heading('Rastreabilidade e observações'),
        table(['Ponto', 'Arquivo de captura usado', 'Estado', 'Trigger [N]', 'Alertas'],
            [[r['point'], r['file'], r['status'], number(r.get('trigger', {}).get('threshold_N')),
              '; '.join(r.get('issues', [])) or 'Sem alertas'] for r in session.records if r['file'] in used_sources]),
        '<ul>'+''.join('<li>'+escape(str(w))+'</li>' for w in result['warnings'])+'</ul>',
        '<p>Relatório do resultado selecionado no momento da exportação. Alterações posteriores nas batidas ou no ajuste não atualizam este arquivo. '
        'Estabilidade numérica e coerência alta não certificam isoladamente um modo físico.</p>']
    html = '''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Relatório modal</title>
<style>body{font:14px Arial,sans-serif;color:#172033;max-width:1100px;margin:36px auto;padding:0 24px;line-height:1.5}
h1,h2,h3{color:#173e69}h2{margin-top:32px;border-bottom:2px solid #d9e2ec}table{border-collapse:collapse;width:100%;margin:14px 0;font-size:12px}
th,td{border:1px solid #cbd5e1;padding:7px;text-align:left;overflow-wrap:anywhere}th{background:#edf2f7}svg{max-width:100%;height:auto}
thead{display:table-header-group}tr{break-inside:avoid}h2,h3{break-after:avoid}@media print{body{margin:0;font-size:11px}svg{max-height:130mm}table{font-size:9px}.mode{break-before:page}@page{size:A4;margin:15mm}}
</style></head><body>'''+''.join(sections)+'</body></html>'
    path = Path(path)
    # Replace only a fully written report; preserve any previous file on failure.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.relatorio_', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(html)
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return path
