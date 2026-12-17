# Análise modal por impacto — roving hammer

Execute **iniciar_modal.bat**. O programa usa o ambiente instalado por `instalar.bat`
e o mesmo driver da versão atual de aquisição. `iniciar.bat` e `iniciar_ponte.bat`
continuam disponíveis para os programas anteriores.

## Uso

Na configuração inicial, informe **Temperatura ambiente no início [°C]**, se
medida. O campo é opcional: vazio significa não informado, sem assumir uma
temperatura padrão. A temperatura fica salva com o ensaio e a configuração.
O horário de início da aquisição é registrado com data, hora e fuso local.

1. Conecte ao **Simulador modal** ou ao **ADS 1800 real**. No equipamento, configure
   previamente sensores, unidades, faixas e condicionamento no Assistente LYNX.
2. Selecione canais distintos para martelo e acelerômetro. Os valores do equipamento
   já são de engenharia: mantenha fator 1 para N e m/s²; para aceleração em g,
   use 9,80665. Outros fatores podem incluir inversão de sinal para a convenção +Z.
   Faixas de saturação são obtidas do equipamento e convertidas pelos mesmos fatores.
3. Informe o contorno da peça por vértices XY em metros, na ordem da borda,
   e um ponto de impacto por linha (`nome; x; y`). Os nomes devem ser únicos.
   Não há quantidade fixa de pontos. A posição XY de cada acelerômetro é fixa durante
   todo o ensaio. Força e aceleração são normais ao plano XY, em Z.
4. Ajuste a taxa, o registro total (inclui o pré-trigger), o limiar em N e as janelas.
   O passa-banda fica ativado inicialmente entre **1 e 500 Hz**, com amostragem
   padrão de **2000 Hz**. É possível desativá-lo ou ajustar os dois cortes.
   **Atualizar desenho** confere a configuração e mostra a geometria.
5. Clique **Iniciar novo ensaio** e escolha a pasta. Uma subpasta exclusiva recebe
   configuração, metadados dos canais, sinais e resultados.
6. Na segunda aba, escolha o ponto e clique **Armar trigger**. Após preencher o
   pré-trigger e observar força abaixo de 50% do limiar, o próximo cruzamento
   dispara uma captura. Um aviso sonoro e a mensagem **Pronto** indicam quando
   o operador pode bater. Há polaridade absoluta, positiva ou negativa.
7. Confira os sinais, FFT da força, PSD da aceleração e alertas. **Aceitar batida** inclui a captura nas médias
   daquele ponto; **Rejeitar batida** preserva os dados, mas os exclui das médias.
   Ao aceitar, o trigger é rearmado automaticamente se a aquisição continuar ativa;
   aguarde novamente o aviso sonoro. Rejeitar não rearma automaticamente.
   A meta de médias é orientativa e não limita capturas.
8. Troque o ponto com o sistema desarmado e sem revisão pendente. O acelerômetro
   permanece na mesma posição. **Parar aquisição** cancela registros incompletos,
   preservando capturas completas para revisão.

Durante a aquisição, use **Cancelar espera** e **Configurar trigger…** para mudar
o limiar em N, a polaridade e o intervalo mínimo sem contato para detectar impacto
duplo (padrão 2 ms). Conclua a revisão pendente antes de alterar. Duração,
pré-trigger e janelas são mantidos para garantir registros compatíveis nas médias.
As próximas capturas registram os parâmetros de trigger utilizados; os alertas
das capturas anteriores permanecem preservados.

**Sair do ensaio** interrompe a aquisição, libera a revisão pendente na interface
e retorna à configuração, sem apagar capturas já salvas. Funciona mesmo quando
a pasta foi removida ou ficou indisponível. Uma captura incompleta é descartada;
batidas completas ainda pendentes permanecem nesse estado no disco disponível.

As curvas temporais mostram dados em SI com passa-banda quando ativado; as FFTs
usam os sinais com remoção de linha de base, passa-banda e janelamento. Enquanto armado, os gráficos temporais
mostram os últimos dois segundos ao vivo. Depois do impacto, mostram o registro
com tempo relativo ao trigger. As FRFs e a coerência usam apenas capturas aceitas.

O seletor de visualização da FRF permite **Magnitude + Fase**, **Parte real + Fase**
ou **Parte real + Parte imaginária**, tanto na aquisição quanto no pós-processamento.
A fase é apresentada em graus, de −180° a +180°; as demais componentes usam
`(m/s²)/N`. No pós-processamento, os dois gráficos comparam a FRF medida e a
ajustada. A troca não recalcula nem invalida os resultados modais.

**Abrir ensaio salvo** reabre a subpasta que contém `session.json`, inclusive sem
conexão ao hardware. Clique em uma captura para rever os sinais e alterar sua
aceitação. A mudança recalcula as médias e atualiza os arquivos. Para um novo
ensaio, a configuração é feita na primeira aba. Configurações JSON podem ser
salvas separadamente e carregadas após conectar, para conferir canais e taxa.
Quando os parâmetros foram confirmados pelo assistente de batidas, o resultado
dele é salvo junto e restaurado ao carregar (detalhes em
`docs/CONFIGURACAO_MODAL_ASSISTIDA.md`).

### Seleção, desabilitação e exclusão de batidas

A lista de capturas aceita seleção múltipla: **Ctrl + clique** alterna linhas e
**Shift + clique** seleciona um intervalo. **Selecionar do ponto atual** marca todas
as capturas do ponto escolhido. As ações valem para todas as linhas selecionadas:

| Ação | Efeito |
|---|---|
| **Aceitar selecionadas** | Inclui nas médias do ponto (também reativa batidas desabilitadas). |
| **Rejeitar selecionadas** | Batida considerada ruim: fora das médias, mantida no ensaio. |
| **Desabilitar selecionadas** | Retira das médias sem julgar a qualidade, por exemplo para testar o efeito na coerência. Aparece em cinza/itálico. |
| **Excluir selecionadas…** | Após confirmação, remove do ensaio. Os arquivos `impacto_*.npz` são movidos para a subpasta `excluidas/` (não são apagados) e a exclusão é registrada em `session.json` (`deleted_captures`). |

Cada ação recalcula as médias, a coerência e os arquivos `frf_ponto_*.csv`, e invalida
o pós-processamento exibido. As cores da lista indicam o estado (verde aceita, vermelho
rejeitada, cinza desabilitada, amarelo pendente). As ações ficam bloqueadas apenas
enquanto um registro está sendo capturado após o trigger. Os botões **Aceitar/Rejeitar
batida** do topo continuam servindo à batida recém-capturada.

### Alterar o tratamento dos sinais durante o ensaio

**Tratamento dos sinais…** (no Monitor de impactos) altera, a qualquer momento do ensaio
ou em um ensaio salvo: filtro passa-banda (ativação e cortes), janela do martelo e sua
duração, janela da resposta, resíduo da exponencial e meta de batidas por ponto.
Durante a aquisição, cancele a espera do trigger antes; no modo automático o trigger é
rearmado ao terminar.

Ao aplicar, **todas as batidas salvas são reprocessadas a partir dos sinais originais**:
espectros dos NPZ, alertas de qualidade (por exemplo, força fora da janela), médias,
coerências e FRFs. Os estados (aceita/rejeitada/desabilitada) são mantidos. Os novos NPZ
são gravados antes de substituir os antigos; se algo falhar, o ensaio permanece como
estava. Cada mudança fica registrada em `session.json` (`processing_changes`, com os
valores antes e depois). Taxa de amostragem, duração do registro e pré-trigger definem
o tamanho dos registros e não podem mudar dentro de um ensaio. O trigger continua sendo
ajustado em **Configurar trigger…**.

## Janelas propostas

| Sinal | Janela | Comportamento |
|---|---|---|
| Martelo | Força (padrão) | Mantém pré-trigger e pulso; fecha após a duração configurada, com transição cosseno nos últimos 20% do pós-trigger da janela. |
| Martelo | Tukey adaptativa | Ajustada a cada batida: janela de Tukey entre os cruzamentos por zero que cercam o pico. Remove a força de sinal oposto antes e depois do contato. Detalhes abaixo. |
| Martelo e aceleração | Retangular | Usa todo o registro sem atenuação. Adequada quando o transitório termina no registro. |
| Martelo e aceleração | Hann | Atenua as extremidades; pode diminuir muito um impacto próximo ao início. |
| Martelo e aceleração | Exponencial comum | Valor 1 no trigger, com continuação exponencial no pré-trigger, decaindo até o resíduo final escolhido; 0,01 corresponde a 1%. Multiplica também a janela de força. |

A janela de força deve conter todo o contato. A exponencial reduz vazamento, mas
introduz amortecimento artificial e pode enviesar a FRF. A FRF de aquisição não é
corrigida; aquisição e pós-processamento compartilham o mesmo cálculo de janelas,
e a identificação considera a constante da exponencial comum,
descrita abaixo. Para resultados quantitativos, prefira registrar
todo o decaimento e conferir o efeito das janelas.

### Janela de força Tukey adaptativa

Ao bater, o sensor de força mostra pequenas parcelas de sinal oposto antes e depois
do pulso. Depois da separação da ponta, a massa à frente do sensor continua vibrando
e o sensor registra essa força de inércia, que não chega à estrutura. Antes do pulso,
lóbulos costumam vir do filtro digital do conversor do equipamento. A janela adaptativa
mantém apenas o contato principal de cada batida:

1. Usa a força **original** (sem o passa-banda do programa), com a linha de base do
   pré-trigger removida, para que o contato detectado não dependa do filtro escolhido.
2. Procura o pico entre o trigger e a **duração da janela de força**, que passa a ser o
   limite de busca. O sinal do pico define a polaridade (martelo positivo ou negativo).
3. A partir do pico, anda para trás e para frente até o primeiro valor no nível de zero:
   cruzamento por zero, ou retorno ao ruído quando não há cruzamento (3 desvios do ruído
   do pré-trigger, no mínimo 0,5% do pico).
4. Aplica uma janela de Tukey com zeros nesses dois pontos. O parâmetro **alfa** (padrão
   0,25) é a fração do contato em transição cosseno: 0 equivale a retangular entre os
   cruzamentos e 1 a Hann. Fora do contato o peso é zero, então não resta força de sinal oposto.
5. A janela é aplicada à força já filtrada, como as demais. Com resposta exponencial, a
   exponencial também multiplica a força.

Cada batida registra a duração do contato em ms e os instantes de início e fim relativos
ao trigger. Esses dados aparecem no painel de qualidade do Monitor e no `session.json`
(`contact`). Há alertas quando a força não volta a zero dentro da busca (aumente a duração
da janela de força) e quando o contato tem menos de 3 amostras. Nesse caso, a posição do
cruzamento tem incerteza de uma amostra e a transição Tukey quase não age: aumente a
taxa de amostragem ou use ponteira mais macia. O impacto duplo continua sendo verificado
no sinal original, então a janela não esconde uma segunda batida.

Efeitos na FRF: o acelerômetro não recebe a mesma janela. Remover lóbulos aumenta um pouco
a área do pulso, e a H1 em baixa frequência cai aproximadamente nessa proporção. Perto do
corte da banda, a mudança no espectro da força é maior. Para conferir, calcule o mesmo
ensaio com **Força** e com **Tukey adaptativa** no pós-processamento e compare as FRFs e
as coerências na banda útil.

Referência para escolha das janelas: [NI — Understanding FFTs and Windowing](https://www.ni.com/en/shop/data-acquisition/measurement-fundamentals/analog-fundamentals/understanding-ffts-and-windowing.html).

## Cálculos e qualidade

- A linha de base é a média da primeira metade do pré-trigger, subtraída antes do
  janelamento. Os dados originais permanecem salvos.
- Para cada ponto, `H1 = média(A · conjugado(F)) / média(|F|²)`, em `(m/s²)/N`.
  São mostrados módulo e fase principal em graus. As médias são espectrais,
  com pesos iguais, sem misturar pontos e sem fazer média dos quocientes individuais.
  O cálculo explicita as densidades unilaterais `G_AF` e `G_FF`, com fator
  comum `1/(fs·N)` e duplicação dos bins internos: `H1 = G_AF/G_FF`.
  São densidades dos sinais já janelados, sem correção de ganho das janelas.
  O fator comum cancela no quociente. O estimador anterior já usava os produtos
  espectrais corretos; não se substitui H1 por `G_AA/G_FF`, que perderia a fase.
- Coerência: `|média(A · conjugado(F))|² / (média(|F|²) · média(|A|²))`.
  É omitida até haver duas batidas aceitas. Duas são o mínimo matemático; várias
  repetições são necessárias para uma avaliação robusta. Coerência alta isolada
  não garante ausência de erro sistemático.
- Frequências com potência de força abaixo de `1e-10` do máximo (ou potência de
  resposta numericamente nula) são mascaradas como NaN. Isso evita divisões
  numéricas inválidas, mas não substitui a seleção da faixa útil de excitação.
- FFT unilateral de amplitude: `|FFT|/N`, duplicando os bins internos, sem duplicar
  DC ou Nyquist. Não há correção de ganho coerente das janelas. Para transitórios,
  as amplitudes dependem do comprimento do registro e da janela; não são PSD.
  Na aquisição, essa visualização permanece para a força. Para a aceleração,
  o gráfico mostra a **PSD da batida selecionada** em `(m/s²)²/Hz`, calculada como
  `|A|² / (fs · soma(w_a²))`, duplicando apenas os bins internos. A janela de
  resposta e o filtro configurados são respeitados. É um periodograma por batida,
  não uma média de Welch; para transitórios o resultado depende da duração e da janela.
  Referência de normalização: [SciPy — periodogram](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.periodogram.html).
- Alertas: contatos de mesma polaridade acima de 20% do pico ou seis desvios
  do ruído (o maior), separados por pelo menos 2 ms abaixo de 5% do pico ou três
  desvios do ruído (o maior). O intervalo é ajustável; pequenas interrupções e
  oscilações de polaridade oposta não são contadas como novos contatos.
  Possível saturação requer atingir/exceder um limite de engenharia ou duas
  amostras consecutivas próximas do mesmo limite (margem de 0,1% da faixa).
  Um pico isolado nessa margem recebe apenas aviso de proximidade do limite.
  Sem limites de engenharia conhecidos não se infere saturação. Outros alertas:
  força com S/R abaixo de 20 dB, RMS no último décimo do registro acima de 20%
  do RMS pós-trigger, e força fora da janela acima de 5% do pico.
- Os critérios são heurísticos, não certificam a batida e não a rejeitam automaticamente.
  Perdas de amostras, descontinuidade temporal e valores não finitos cancelam a captura.

### Estimadores H1, H2 e Hv

A FRF média das batidas aceitas pode ser estimada de duas formas, a partir das
mesmas densidades espectrais:

| Estimador | Fórmula | Quando usar |
|---|---|---|
| **H1** (padrão) | Sfa/Sff | Ruído na resposta não o enviesa; ruído na força o puxa para baixo. É o usual em ensaios de impacto, em que a força tem alta relação sinal/ruído. |
| **H2** | Saa/Saf | Ruído na força não o enviesa; ruído na resposta o puxa para cima. Pode representar melhor os picos de ressonância quando a resposta domina e a força é limpa. |
| **Hv** | √(Saa/Sff) com a fase de Sfa | Estimativa de mínimos quadrados totais: considera ruído na força **e** na resposta. Com um acelerômetro por FRF, é a média geométrica √(\|H1\|·\|H2\|), com a mesma fase. Fica sempre entre H1 e H2. |

Sff e Saa são as autoespectrais médias da força e da aceleração, e Sfa a espectral
cruzada. A coerência é |H1|/|H2| = γ². Portanto, H2 ≥ H1 em módulo, e as duas coincidem
onde a coerência é 1 e em ensaios com uma única batida. A fase é a mesma nas duas, pois
Saa é real; só o módulo difere. O mesmo vale para Hv = H1/γ. Onde as curvas se afastam, a coerência é baixa: tipicamente
em antirressonâncias e em faixas em que a resposta é só ruído, onde a H2 cresce muito.

- **Monitor de impactos:** o campo **Estimador** mostra H1, H2, Hv, **H1 e H2** ou **H1, H2 e Hv**
  sobrepostas (H1 em verde, H2 em laranja, Hv em azul-claro), em todas as visualizações da FRF. A escala vertical
  acompanha a curva principal. A curva sobreposta pode ampliá-la em até metade da
  amplitude da principal, e o restante fica cortado na borda do gráfico.
- **Pós-processamento:** **Estimador da FRF (ajuste e comparação)**, no grupo de tratamento,
  define qual FRF entra na identificação modal e na comparação medida × ajustada. A coerência
  não muda. A escolha fica registrada em `treatment.estimator` no resultado e no relatório.
  Com H2, os alertas lembram de comparar com a H1.

### Força e aceleração no tempo: original, janelada e zoom

Ao revisar uma batida, os gráficos de força e de aceleração no tempo mostram dois sinais
ao mesmo tempo:

- **original** (azul): o sinal que a janela recebe, com a linha de base do pré-trigger
  removida e o passa-banda aplicado quando ativado;
- **janelada** (laranja, desenhada por cima): o mesmo sinal multiplicado pela janela, ou
  seja, exatamente o que entra na FFT, nas FRFs e na coerência. Na força, isso é a janela
  de força (Força, Tukey adaptativa…) vezes a exponencial comum, quando usada. Na aceleração,
  é a janela da resposta.

Onde as curvas coincidem, a janela vale 1. A diferença mostra o que a janela remove ou
atenua: o decaimento sob a exponencial, ou a força de sinal oposto fora do contato com a
Tukey adaptativa. Durante a espera do trigger, os gráficos mostram o sinal ao vivo, sem a
curva janelada.

Os gráficos de força e aceleração têm o botão **Restaurar zoom**. O zoom é sincronizado
entre os dois (mesmo trecho de tempo) e mantido ao trocar de batida. A exibição ao vivo,
durante a espera do trigger, tem seu próprio zoom, separado do zoom das batidas salvas.

### Zoom nos gráficos

Todos os gráficos do Monitor, do pós-processamento (comparação de FRFs, coerências e
diagrama de estabilização) e do assistente têm zoom:

| Ação | Efeito |
|---|---|
| Roda do mouse | zoom horizontal em torno do cursor |
| Shift + roda | zoom vertical em torno do cursor |
| Arrastar com o botão **direito** | zoom do retângulo desenhado (nos dois eixos) |
| Arrastar com o botão esquerdo | desloca o trecho com zoom |
| Duplo clique | volta à faixa inteira |

- Em eixo de frequência logarítmico, o zoom e o deslocamento são proporcionais em décadas.
- Com zoom só horizontal, o eixo vertical se ajusta ao trecho visível. Todas as amostras
  do trecho são desenhadas, então um zoom profundo não perde detalhe.
- O zoom é mantido quando os dados são redesenhados: nova batida, nova média, mudança de
  estimador ou de escala.
- Gráficos com o mesmo eixo acompanham o zoom um do outro: força e aceleração; magnitude
  e fase da FRF, no Monitor e na comparação do pós-processamento; e, no assistente, os
  gráficos no tempo e as PSDs.
- No diagrama de estabilização, o clique simples continua marcando polos. Ali, o
  deslocamento é feito com **Shift + arrastar**, e o duplo clique restaura quando feito
  fora de um polo.

O zoom é apenas visualização: nenhum cálculo ou arquivo muda.

### Escalas dos gráficos

Cada gráfico espectral tem seus próprios seletores de escala no cabeçalho
(`y:` e `x:`), independentes entre si:

| Gráfico | Eixo y | Eixo x (frequência) |
|---|---|---|
| FFT da força janelada (Monitor) | Linear ou Log (décadas); Log + Log = log × log | Linear ou Log |
| PSD da aceleração (Monitor) | Linear ou Log (décadas) | Linear ou Log |
| FRF — magnitude (Monitor e comparação do pós-processamento) | Linear, em (m/s²)/N, ou dB = 20·log₁₀(\|H\| / 1 (m/s²)/N) | Linear ou Log |
| FRF — fase ou partes real/imaginária, coerência | linear | Linear ou Log |

- Em dB, 0 dB = 1 (m/s²)/N e cada 20 dB é um fator 10. Ressonâncias e antirressonâncias
  aparecem com o mesmo destaque. A escala vale também para as curvas sobrepostas (H2, Hv)
  e para a FRF ajustada. Partes real e imaginária têm sinal: o seletor dB fica desativado
  nessas visualizações.
- Em escalas log (y de FFT/PSD e eixo x), valores nulos não têm posição e não são
  desenhados. Um eixo de frequência log começa no primeiro bin acima de 0 Hz.
- As marcas dos eixos lineares usam valores redondos (passos de 1, 2, 2,5 ou 5 × 10ⁿ), e a
  fase usa ±90° e ±180°. As escalas log usam marcas 1-2-5 por década.
- **FFT da força normalizada:** a caixa **Normalizada (%)** no cabeçalho da FFT da força exibe
  a amplitude em porcentagem do maior valor na faixa mostrada (100% = máximo; com passa-banda,
  a faixa vai até o corte superior). Funciona com y Linear ou Log (marcas em 1%, 10%, 100%)
  e serve para ler onde o espectro do martelo cai, por exemplo a 10% do máximo (−20 dB).
  É apenas visualização: a FFT salva, as FRFs, a coerência e os arquivos continuam com a
  força em N.
- A aba **Coerências** do pós-processamento e o assistente mantêm suas caixas de
  frequência em escala logarítmica.

As escalas mudam apenas a exibição: valores calculados, arquivos e ajuste não são alterados.

## Arquivos

- `session.json`: geometria, configuração congelada, canais, fatores, pontos,
  arquivos de captura, critérios de qualidade e decisões de revisão.
- `impacto_<id>.npz`: os sinais são **sempre salvos brutos**, sem remoção de linha de
  base, filtro ou janela: `time`; `force_raw` e `accelerations_raw` nas unidades de
  engenharia informadas pelo equipamento; `conversion_factors` (martelo e acelerômetros);
  `force_N`, `acceleration_m_s2` (e `accelerations_m_s2` com vários sensores) = bruto × fator.
  `F`, `A` (e `responses_A`) são espectros derivados com o tratamento vigente, usados
  na aquisição. O pós-processamento sempre recalcula a partir dos sinais brutos.
  Todas as capturas completas são salvas antes da revisão. Arquivos de versões anteriores
  (sem `*_raw`) continuam válidos: seus sinais em N e m/s² também não têm filtro nem janela.
- `frf_ponto_<índice>.csv`: frequência, partes real e imaginária da H1, módulo,
  fase em graus, coerência, fase desdobrada e, nas últimas colunas, a H2 e depois a Hv
  (partes real e imaginária, módulo e fase de cada uma). As colunas anteriores mantêm suas posições. O índice
  corresponde à ordem dos pontos em `session.json`.
- **Gravação e desempenho.** Na interface, a compressão de cada `impacto_*.npz` e a
  escrita dos `frf_ponto_*.csv` acontecem em segundo plano, para a tela não travar após
  cada batida ou decisão (os CSV aguardam cerca de 0,5 s; decisões seguidas no mesmo ponto
  gravam o arquivo uma vez, com o conteúdo mais recente). Os arquivos são escritos em um
  `.tmp` e renomeados, de modo que nunca fica um arquivo pela metade. Antes de alterar o
  tratamento, excluir batidas, sair do ensaio ou fechar o programa, tudo o que está
  pendente é gravado. Uma falha de gravação aparece na barra de status.
  Ao abrir, o programa confere apenas os cabeçalhos dos `.npz` (formato e tamanho); os
  valores são verificados quando a batida é usada, o que torna a abertura quase
  instantânea. Uma captura listada em `session.json` cujo arquivo não existe (por
  exemplo, programa fechado no meio da gravação) é ignorada, com aviso na barra de status.
  Espectros já calculados ficam em memória (até ~256 MB) e só são recalculados quando o
  tratamento muda; nada disso altera os valores calculados ou gravados.
- **Exportar sinais da batida selecionada**: CSV com tempo, força e aceleração.
  Com filtro ativado, inclui as colunas originais e as colunas de força e aceleração
  filtradas, identificadas no cabeçalho.

## Filtro passa-banda

A configuração contém **Ativar filtro passa-banda em todos os resultados**, corte
inferior e corte superior em Hz. Novos ensaios usam o filtro ativado em 1–500 Hz.
O corte superior precisa ser estritamente menor que metade da amostragem: 1000 Hz
de amostragem não comporta esse corte; o novo padrão de amostragem é 2000 Hz.
Não há alteração automática dos cortes quando o usuário escolhe outra taxa.

O filtro é Butterworth causal, implementado em seções de segunda ordem (SOS), com
protótipo de ordem 4 (passa-banda de 8 polos). A mesma função de transferência é
aplicada à força e à aceleração. No registro capturado, remove-se a linha de base
do pré-trigger, aplica-se o filtro e só então as janelas e FFTs. As FRFs H1 e a
coerência usam esses espectros; frequências fora dos cortes são mascaradas. O
pós-processamento modal aplica o mesmo filtro aos sinais originais antes de sua
janela exponencial comum, e restringe o ajuste à banda configurada.

Na visualização ao vivo, o filtro conserva o estado entre blocos. Para cada batida
completa, ele é reiniciado sobre o registro com pré-trigger e linha de base removida,
para garantir reprocessamento determinístico. Pode haver diferença de transiente
entre a curva ao vivo e o registro final. Confira o início e o decaimento dos sinais
filtrados e ajuste pré-trigger, duração e janela de força para incluir sua resposta.
O filtro introduz atraso e transientes; não é um filtro de fase zero.

O trigger e os indicadores de qualidade da batida usam os sinais originais, evitando
que o filtro esconda saturação ou que seu transiente seja confundido com impacto
duplo. Os arquivos NPZ preservam esses sinais originais e os espectros processados;
o CSV de exportação permite comparar sinais originais e filtrados. O relatório modal
exportado também registra a configuração do filtro.

A configuração do filtro é salva com o ensaio. Arquivos antigos que não possuem
esses campos são abertos com filtro desativado para preservar suas FRFs existentes;
novas configurações e ensaios partem do filtro ativado por padrão.

O simulador gera impactos periódicos e duas respostas modais causais, próximas
de 35 e 90 Hz. Serve para experimentar o fluxo e verificar a apresentação; não
usa a geometria para resolver um modelo físico da peça.

Esta versão implementa aquisição, análise de FRFs e pós-processamento modal,
com um ou mais acelerômetros fixos. A conexão real reutiliza o driver existente; deve ser
validada na bancada com os sensores e o ADS 1800 conectados.

## Pós-processamento: frequências, amortecimentos e formas modais

### Vários acelerômetros no mesmo ensaio

O acelerômetro dos campos originais é **A1**. Para incluir outros, conecte ao
equipamento ou simulador e clique **Adicionar acelerômetro** na configuração.
Cada linha possui nome, **seletor de canal**, X, Y e fator SI. O seletor mostra
o número CH, nome e unidade informados pelo equipamento. Use **Remover selecionado**
para excluir uma linha. Configurações salvas restauram as escolhas; um canal
ausente após reconectar é marcado como indisponível e precisa ser corrigido.
Cada sensor e o martelo devem
usar canais distintos e disponíveis. Coordenadas são em metros; o fator converte
as unidades de engenharia do canal para m/s². Todos medem em Z, perpendicular
ao plano da peça. Os sensores permanecem fixos enquanto o martelo muda de ponto.
O desenho identifica as posições de todos eles.

Um único trigger captura força e todas as acelerações simultaneamente, com os
mesmos tempos e janelas. A aceitação/rejeição vale para a batida completa. Os
alertas identificam o sensor, e a lista **Acelerômetro** alterna o sinal temporal,
PSD, FRF e coerência exibidos. Os demais canais continuam sendo gravados.

No pós-processamento, escolha **MISO — acelerômetro selecionado** ou
**MIMO — todos os acelerômetros**. MISO usa as FRFs dos pontos de impacto para
o acelerômetro escolhido. MIMO exige ao menos dois acelerômetros e dois pontos
com batidas suficientes e usa conjuntamente todos os pares saída–entrada.
Os impactos continuam sequenciais (roving hammer): não há vários martelos simultâneos.
Trocar o método ou a referência invalida o resultado exibido. Exporte antes
de trocar, se desejar conservar o ajuste.

O ajuste MIMO usa o LSCF do sdypy-EMA com denominador comum a todas as FRFs
da matriz, seguido de LSFD por par. Para cada modo simples, monta-se a matriz
de resíduos (acelerômetros × impactos) e aplica-se SVD para separar as formas
de entrada e de saída. Isso evita concatenar formas normalizadas de referências
distintas. A animação mostra a forma nos pontos de impacto; a tabela também
apresenta as componentes nos acelerômetros, em escala própria. As duas formas
são normalizadas separadamente e não possuem escala de massa comum.

O seletor de comparação apresenta pares como `A2 ← P3`. O relatório contém
o mapeamento dos pares, constantes modais, valores singulares, erro da aproximação
de posto 1, formas e FRFs reconstruídas. `formas_modais.csv` usa pontos de impacto;
`formas_acelerometros.csv` contém as formas de saída. Erro de posto 1 acima de
10% gera alerta. Esse método global pressupõe modos simples; não é uma implementação
de PolyMAX/p-LSCF matricial e não garante separar modos exatamente repetidos.
O modo MIMO usa exclusivamente sdypy-EMA; o motor anterior permanece disponível
em MISO. Se alguma FRF for excluída por qualidade/lacunas, o cálculo MIMO solicita
revisão da faixa/coerência para preservar uma matriz completa, sem preencher dados
faltantes com zero. MISO continua disponível para trabalhar com uma referência.

Ensaios antigos com um acelerômetro continuam compatíveis. Ensaios com vários
sensores usam o formato de sessão 2 e incluem nos NPZ `accelerations_m_s2`
(amostras × sensores) e `responses_A` (sensores × frequências), na ordem da
configuração. As colunas antigas continuam representando A1. As FRFs de A1
mantêm o nome original; as demais têm sufixo `_acelerometro_2`, `_acelerometro_3`,
etc. A exportação de sinais inclui todos os acelerômetros, com seus nomes.

O simulador oferece um martelo e sete canais de aceleração para experimentar
o fluxo; suas respostas são sintéticas e não derivam da geometria cadastrada.
O importador de CSV histórico continua limitado a um acelerômetro, pois seu
formato possui apenas tempo, força e uma resposta; remova os adicionais antes
de usar essa importação.

Na aba **3. Pós-processamento modal**, após parar a aquisição ou abrir um ensaio salvo:

1. Defina a faixa de análise em Hz, a coerência mínima (padrão 0,8) e o mínimo de
   batidas aceitas por ponto (padrão 2). Pontos sem dados suficientes são excluídos
   e identificados nos alertas; suas amplitudes não são preenchidas com zero.
2. Ajuste o **Tratamento dos sinais no pós-processamento**: passa-banda (ativação e
   cortes), janela da força (Força, Tukey adaptativa, Retangular, Hann), duração/busca
   da janela de força, alfa da Tukey, janela da resposta (Exponencial, Retangular, Hann)
   e o resíduo da exponencial comum (0,01 por padrão; 1 equivale a sem janela). Os campos
   partem dos valores do ensaio. Uma resposta Hann do ensaio entra como Retangular, porque
   Hann na resposta enviesa amortecimentos; ela continua disponível como escolha explícita,
   com alerta. O pós-processamento sempre recalcula as FRFs dos **sinais brutos** das batidas
   **atualmente aceitas**. O ensaio, suas janelas e suas FRFs de aquisição permanecem
   intactos. A faixa do ajuste precisa ficar dentro do passa-banda escolhido.
   **Restaurar valores do ensaio** volta aos parâmetros gravados. **Aplicar este tratamento
   ao ensaio…** grava-os no ensaio e reprocessa as batidas, como **Tratamento dos sinais…**
   no Monitor. Resultados, relatório e `modos.json` registram o tratamento usado (`treatment`).
3. Deixe os candidatos vazios para detecção de picos, ou informe frequências
   iniciais separadas por `;`, por exemplo `35; 90`. Ajuste a proeminência dos
   picos e o máximo de candidatos automáticos (até 12). Picos são candidatos,
   não uma certificação de que existe um modo estrutural.
4. Clique **Calcular frequências, amortecimentos e modos**. O ajuste ocorre em
   segundo plano. A tabela apresenta frequência natural não amortecida em Hz e
   razão de amortecimento ζ em porcentagem. A frequência amortecida também é exportada.
5. Selecione uma linha da tabela para animar a forma modal, pausar a animação ou
   alterar sua ampliação. A tabela inferior contém os valores assinados em cada
   ponto. A maior componente é normalizada para +1; não são deslocamentos em metros.
   Na vista da forma modal:
   - **arrastar** gira (azimute e elevação), a **roda** dá zoom, **Shift + arrastar** ou
     o botão do meio desloca, e o **duplo clique** restaura;
   - **Vista** oferece Isométrica, Superior (XY), Frontal (XZ) e Lateral (YZ). A vista
     superior tem a mesma orientação da geometria da configuração: X para a direita e Y
     para cima;
   - **Malha** liga a superfície triangulada (Delaunay) entre os pontos medidos, colorida
     pelo deslocamento (azul +Z, laranja −Z, mais clara perto de zero). Com menos de três
     pontos ou pontos alinhados, só os pontos aparecem;
   - os nomes dos pontos e dos acelerômetros ficam desligados por padrão (caixas **Nomes
     dos pontos** e **Nomes dos acelerômetros**). Ao passar o mouse sobre um ponto,
     aparecem o nome e o valor modal;
   - pequenos eixos X/Y/Z no canto indicam a orientação atual.
6. Compare FRF medida (azul) e ajustada (laranja), escolhendo cada ponto. O erro
   mostrado usa a FRF complexa nos bins válidos, não somente seu módulo. Revise
   candidatos e faixa se o ajuste não representar as ressonâncias medidas.
7. **Salvar pós-processamento** cria uma subpasta exclusiva no ensaio com `modos.json`,
   `modos.csv`, `formas_modais.csv` e `frfs_ajustadas.npz`. O JSON inclui geometria,
   parâmetros, alertas e identificação das capturas utilizadas. O NPZ contém as
   FRFs medidas e ajustadas complexas, frequências, coerência e nomes dos pontos.

**Pontos usados no pós-processamento.** A lista abaixo do tratamento mostra cada
ponto de impacto com o número de batidas aceitas entre parênteses. Desmarcar um
ponto o retira do ajuste, da identificação (MISO e MIMO), da matriz MAC, da média
das FRFs e do relatório, sem apagar a geometria nem as batidas. A escolha fica
salva no `session.json` (`post_excluded_points`) e volta ao reabrir o ensaio. Na
vista dos modos, os pontos excluídos aparecem como um “×” cinza, sem
deslocamento. A aba **Coerências** continua mostrando todos os pontos, para
ajudar a decidir quais excluir. O relatório lista os pontos excluídos.

Mudar configurações ou a aceitação de uma captura invalida o resultado exibido.
Os relatórios já exportados são snapshots das capturas listadas no próprio relatório.
Não é necessário conectar ao ADS para pós-processar um ensaio salvo.

### Média das FRFs de todos os pontos

No seletor de ponto da comparação FRF medida × ajustada, o último item, **Média de todos os
pontos** (presente quando há mais de uma FRF), mostra:

- no gráfico superior, a **média dos módulos** |H| de todas as FRFs do resultado (medida, contínua;
  ajustada, tracejada), em escala linear ou dB e com frequência linear ou log;
- no inferior, a **coerência média** das FRFs.

A média é calculada bin a bin, ignorando bins sem valor em alguma FRF (o rodapé avisa quando
isso acontece). É a média dos **módulos**, não a média complexa. FRFs de pontos em lados opostos
de uma linha nodal têm sinais opostos, e a média complexa cancelaria esses modos; a média dos
módulos mostra todos os modos como picos. Por isso ela serve como **indicador de modos**, para
conferir se nenhum pico ficou sem modo identificado, e **não é uma FRF física**: não tem fase,
e a visualização de fase ou de partes real/imaginária fica desativada nesse item. O rodapé
mostra o erro complexo médio do ajuste entre as FRFs. Com MIMO, entram todos os pares
acelerômetro ← ponto. É apenas exibição: o ajuste e os arquivos não mudam.

### Análise das coerências

A aba **Coerências**, ao lado do diagrama de estabilização, mostra a coerência de cada
FRF. Após **Calcular frequências…**, usa exatamente as FRFs do ajuste (MISO ou MIMO).
Antes do ajuste, **Atualizar coerências** recalcula das batidas aceitas atuais com a
faixa, a exponencial e o acelerômetro escolhidos, incluindo pontos com uma única batida
(mostrados como sem coerência).

A tabela traz, para cada FRF, batidas usadas, coerência mínima e média na faixa,
porcentagem dos bins acima da **coerência mínima** e o valor nos modos identificados
(menor valor no bin mais próximo e nos vizinhos). A primeira linha é a média de todas
as FRFs. Linhas em vermelho têm menos de 80% da faixa acima do limite ou um modo abaixo
dele. Ao selecionar uma FRF, o gráfico a destaca sobre as demais (cinza), com o limite
tracejado em laranja e as frequências dos modos em roxo, e lista as faixas abaixo do
limite. A escala de frequência pode ser logarítmica. **Exportar coerências…** grava um CSV
com frequência e uma coluna por FRF.

Mudar a faixa ou o limite reanalisa sem recalcular. Mudar batidas, exponencial ou
acelerômetro limpa a aba até novo cálculo. Coerência baixa em antirressonâncias é
esperada; nas ressonâncias, costuma indicar ruído, não linearidade ou batidas inconsistentes.

### sdypy-EMA: identificação e diagrama de estabilização

O motor padrão é **sdypy-EMA 0.31.0**, sucessor do pyEMA, instalado por
`instalar.bat`. Usa LSCF para identificar polos em várias ordens e LSFD para
obter constantes modais complexas e reconstruir as FRFs. A ordem polinomial
máxima padrão é 20, correspondente à ordem dinâmica máxima 40.

Na aba **Diagrama de estabilização**, as cores distinguem polos novos,
estabilidade de frequência, frequência + amortecimento e também forma modal
(MAC). As tolerâncias iniciais são 1%, 5% e MAC mínimo 0,95, ajustáveis.
O MAC entre ordens exige pelo menos dois pontos comuns. Estabilidade numérica
não certifica um modo físico. A seleção automática procura polos repetidos
próximos dos picos; quando não há candidatos, o diagrama fica disponível para
seleção manual. Clique em uma ocorrência de cada modo e em **Aplicar polos
selecionados (LSFD)** para recalcular. Evite selecionar várias ordens do mesmo modo.

As frequências selecionadas aparecem como linhas tracejadas no diagrama, na
comparação de FRFs e nos gráficos espectrais da aquisição. A matriz MAC (aba **MAC**,
descrita abaixo) compara as formas selecionadas; com um único ponto não permite
distinguir formas.
A animação preserva a fase relativa das componentes complexas. O relatório inclui
partes real e imaginária das formas, constantes modais, formas reais equivalentes,
Auto-MAC e `estabilizacao.csv`, além dos arquivos descritos acima.

A acelerância com janela comum é convertida em receptância dividindo por
`(α + iω)²`. Os polos identificados são corrigidos somando `α` à parte real;
a reconstrução é reconvertida para acelerância. Essa correção não elimina
truncamento, ruído ou erros de modelo. A coerência determina a elegibilidade
dos pontos e polos e os bins usados no erro; o LSCF usa uma grade uniforme,
sem ponderação por coerência. Apenas falhas espectrais de até dois bins e
no máximo 5% da faixa são interpoladas, com aviso; lacunas maiores excluem o ponto.

Referências: [projeto sdypy-EMA](https://github.com/sdypy/sdypy-EMA),
[documentação da biblioteca](https://sdypy-ema.readthedocs.io/en/latest/code_documentation.html).
A dependência é distribuída sob licença MIT.

### Motor alternativo: ajuste de modos reais e efeito da janela

O modelo é uma soma de modos reais de acelerância com frequências e amortecimentos
comuns a todas as FRFs. Os coeficientes modais reais são ajustados separadamente
por ponto, preservando sinais relativos. O modelo usa:

`H(s) = Σ r_j s² / (s² + 2 ζ_j ω_j s + ω_j²) + c0 + c2 (s / 2π)²`

Os dois termos adicionais aproximam contribuições de modos fora da faixa. Um ajuste
de mínimos quadrados complexo estima frequências e amortecimentos; a cada iteração,
os coeficientes são resolvidos por mínimos quadrados lineares reais. Cada FRF é
normalizada por seu RMS na faixa para evitar que apenas o ponto mais forte domine
o ajuste. Bins com baixa coerência ou divisão espectral inválida são excluídos.
Com mínimo de uma batida, a ausência de coerência é avisada e o filtro não se aplica
àquele ponto. Em faixas muito extensas, há redução de bins para limitar o custo,
preservando vizinhanças dos candidatos na resolução original.

A mesma janela `exp(-αt)` é aplicada à força e à aceleração, após remover
a média da primeira metade do pré-trigger e aplicar o passa-banda, se ativado.
`α = -ln(resíduo) / duração entre o trigger e a última amostra`.
A janela de força é a mesma da aquisição; deve conter todo o pulso.
A resposta transformada corresponde a `H(α + iω)`, onde o modelo
é avaliado durante o ajuste. Assim, o amortecimento retornado é o parâmetro físico
do modelo, levando em conta o decaimento exponencial introduzido. Isso evita aplicar
uma correção simplificada a FRFs calculadas com janelas diferentes nos dois canais.
A correção não elimina erros de truncamento, ruído ou inadequação do modelo.

## Configuração assistida por batidas

As etapas principais ficam na navegação lateral. Na configuração, as abas
superiores separam conexão e seleção de canais, geometria e posições, e parâmetros
das batidas. O botão **Assistente por batidas…** mantém geometria e canais e abre
automaticamente o martelo bruto ao vivo no topo, com ajustes à esquerda. Abaixo
ficam os gráficos da última batida: força e sua PSD, aceleração selecionada e sua
PSD ou coerência. As janelas são regiões verdes sobre os sinais.
A primeira batida define trigger de 50% do pico
e duração baseada no decaimento mais 5%; a segunda verifica variação de pico e
decaimento até 10%, complementada pela coerência entre as duas batidas. O padrão
de qualidade é coerência ≥0,90 em 80% da banda avaliável, com exclusão de
frequências sem sinal suficiente. A taxa continua sendo a menor anunciada com margem para a
banda desejada. O bloco é consequência desses valores, sem completar amostras
para potência de dois. A necessidade de janela é indicada automaticamente.
Ranges são orientações em N e m/s² para ajuste no condicionador, sem escrita no
equipamento. Veja [critérios e operação](docs/CONFIGURACAO_MODAL_ASSISTIDA.md).

Referências: [B&K — Structural Testing, Part 2](https://www.bksv.com/doc/br0507.pdf),
[artigo sobre aplicação e correção da janela exponencial](https://www.sciencedirect.com/science/article/pii/S0888327096900849),
[SciPy — least_squares](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html).

### Matriz MAC

A aba **MAC** do pós-processamento mostra o Modal Assurance Criterion entre todos os
pares de modos identificados, nos dois motores (sdypy-EMA e ajuste próprio):

MAC(i, j) = |φᵢᴴ φⱼ|² / ((φᵢᴴ φᵢ)(φⱼᴴ φⱼ))

calculado com a forma complexa nos pontos comuns a todos os modos. O valor 1 indica a
mesma forma (a escala e o sinal não importam) e 0 indica formas ortogonais; a diagonal
vale 1. O mapa de cores vai de branco (0) a azul-escuro (1), com o valor em cada célula
e o valor exato ao passar o mouse.

Pares fora da diagonal com MAC igual ou acima do limite ajustável (padrão 0,90) recebem
contorno vermelho e são listados abaixo do mapa. Isso indica modos pouco distinguíveis
com a malha medida: pontos insuficientes ou mal distribuídos, modo duplicado ou polo
espúrio. A aba também mostra a complexidade de cada modo:
- **MPC** (colinearidade de fase): 1 = modo real;
- **MPD** (desvio médio de fase): 0° = modo real.

Valores longe disso indicam modo complexo, por amortecimento não proporcional, modos
próximos ou ruído. A matriz é exportada em `mac.csv` com os demais resultados.

### Interpretação das formas e limitações

Para uma estrutura linear, recíproca e com modos reais, o coeficiente modal da FRF
de cada ponto é proporcional ao produto da componente naquele ponto pela componente
na referência fixa. Isso permite recuperar formas relativas por roving hammer.
Não há normalização por massa nem intervalos estatísticos de confiança.
O motor sdypy-EMA permite formas complexas e diagrama de estabilização;
o motor alternativo mantém a hipótese de modos reais.

A animação representa apenas os graus de liberdade Z nos pontos medidos. A malha
liga os pontos medidos por triângulos planos, como recurso visual: não é uma
interpolação física, e os vértices não medidos do contorno não recebem deformação. O marcador do acelerômetro indica
a posição da referência, não um apoio ou restrição de deslocamento. A animação
é lenta e a amplitude é ampliada para visualização; não reproduz o tempo físico.

Modos com nó no acelerômetro fixo ou pouco excitados pelo martelo podem ser
inobserváveis. Modos repetidos e muito próximos podem não ser separados por uma
única referência. A busca automática pode omitir modos fracos; use candidatos
manuais e compare o ajuste das FRFs. O ajuste atual restringe ζ entre 0,001% e 30%.
São sinalizados amortecimento no limite, largura modal menor que dois bins,
frequência no limite de um candidato, mau condicionamento e erro de ajuste acima
de 20%. Os parâmetros continuam sendo estimativas que precisam de avaliação.

## Relatório do ensaio

Após calcular e selecionar os modos, use **Gerar relatório…** no pós-processamento.
Escolha onde salvar o arquivo HTML. Ele contém as figuras incorporadas e pode ser
aberto offline em um navegador, compartilhado como um único arquivo e impresso
em PDF pelo comando de impressão do navegador.

O relatório inclui dados e configurações do ensaio, data/hora de execução com
fuso, data de geração, temperatura ambiente, contorno, canais e coordenadas dos
acelerômetros e impactos. Informa frequências naturais, amortecidas e amortecimentos,
coerências mínimas/médias por FRF e valores nos bins próximos de cada modo,
curvas de coerência, figuras dos modos e tabelas XY/Z real/Z imaginário/|Z|.
No MIMO, as componentes nos acelerômetros aparecem em uma tabela de saída com
escala própria. Também lista as capturas usadas e os alertas do ajuste.

Seções adicionais, numeradas automaticamente:
- **MPC e MPD** de cada modo na tabela de frequências;
- **Matriz MAC**, em mapa de cores com valores, e os pares de modos com MAC ≥ 0,90;
- **Diagrama de estabilização**, quando o motor sdypy-EMA foi usado;
- **FRF média de todos os pontos**, em dB, medida e ajustada, com os modos marcados e a
  **coerência média** abaixo, com a linha da coerência mínima;
- **Batidas por ponto**: aceitas, rejeitadas, desabilitadas e pendentes, pico médio,
  variação do pico e duração média do contato (Tukey adaptativa);
- **Histórico de tratamento e exclusões**, quando houve mudanças de tratamento durante o
  ensaio (valores antes → depois) ou batidas excluídas.

As figuras modais mostram a parte real em fase 0°, sem interpolar pontos não
medidos. Z modal é adimensional, sem normalização por massa; não é deslocamento
em metros. A identificação das batidas utilizadas torna o relatório rastreável.
O botão fica desabilitado enquanto o cálculo está desatualizado ou não há modos.

O horário de execução é registrado nos novos ensaios ao iniciar a aquisição.
Sessões antigas/importadas sem esse registro mostram **Não informado**; o horário
de criação/importação da pasta ou geração do relatório não é usado como substituto.
Temperatura não medida permanece **Não informado**, e coerência indisponível
permanece **Não disponível**. O HTML é uma cópia dos resultados no instante da
exportação; alterações posteriores exigem gerar outro relatório.

## Importação de ensaios CSV históricos

Na configuração, defina a geometria e os pontos e use **Importar CSV**.
São aceitos os cabeçalhos do sistema ADS antigo e do programa atual, com
tempo, martelo e acelerômetro. Unidades lbf e g são convertidas para N e m/s²;
unidades desconhecidas e descontinuidades temporais são rejeitadas.

Escolha explicitamente início/fim, ponto de impacto, trigger, duração,
pré-trigger e filtro. Confirme que o intervalo corresponde à mesma estrutura
e ponto. Cada importação cria um ensaio separado para o intervalo escolhido.
Não há agrupamento automático de dez batidas nem inferência de coordenadas.
Batidas usadas para demarcar séries devem ficar fora do intervalo selecionado.

Todas as capturas entram como **pendentes**: revise os sinais e alertas antes
de aceitar ou rejeitar cada uma. Contatos adicionais dentro de um registro
permanecem no sinal para a avaliação de impacto duplo. A origem, as conversões
e o intervalo ficam registrados; o CSV original permanece intacto.
Para arquivos amostrados a 1000 Hz, o corte superior sugerido é 450 Hz,
pois o corte precisa ficar abaixo de Nyquist (500 Hz).
