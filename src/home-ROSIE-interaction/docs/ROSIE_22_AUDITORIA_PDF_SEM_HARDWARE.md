# ROSIE Interaction — auditoria dos relatórios PDF (Simbionte)

## Atualização de 14/11/2026 — relatórios por execução

O fluxo oficial agora usa `export_completed_reports()`, com um PDF por execução
encerrada que tenha atividade, em `official/data/tarefa/sessao_execucao/`.
`export_reports()` sem tarefa permanece uma ferramenta de diagnóstico explícita,
com saída em `diagnostics/sessao/`; os testes históricos abaixo se referem a essa
exportação de diagnóstico. As regras de organização e os conteúdos de cada prova
estão no [guia de inicialização](ROSIE_GUIA_INICIALIZACAO.md#organização-dos-pdfs-das-provas).

O teste `test_interaction_task_pdf_layout.py` valida os cinco tipos de tarefa,
ausência de PDF na inicialização/durante ações, isolamento dos registros,
reexportação sem duplicata, associação tardia, imagem indisponível, falha de
renderização com preservação do arquivo anterior, migração do banco e tabelas
longas. A inspeção das coordenadas extraídas pelo Poppler verifica os limites das
páginas e a repetição de cabeçalhos. Fotografias sintéticas são identificadas como
tal e nunca demonstram uma execução física.

Foram também renderizados registros históricos a partir de uma **cópia somente
para revisão** do SQLite local. Datas ou tempos completos ausentes nesses registros
continuam indisponíveis, sem estimativas retroativas. O banco e as evidências de
produção não são alterados por essa revisão.

Para repetir o teste de diagramação, com ReportLab, Pillow e `poppler-utils`:

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m pytest -q \
  ros2/interaction_pkg/test/test_interaction_task_pdf_layout.py
```

## Auditoria histórica

**Base da análise:** exportação do código no commit `5b36c42` (`ROSIE_DIALOGUE_REVISAO.zip`). A mudança de mensagens de início no commit `8408d2a` não altera `reporting.py`. Os resultados abaixo são de **dados fictícios**, não de testes na ROSIE física.

## Escopo

Verificar diretamente os PDFs produzidos por `ReportRecorder.export_reports()` sem microfone, ROS 2, Vision real ou movimento, com arquivos temporários e leitura automática do texto/imagens exportadas.

O teste `ros2/interaction_pkg/test/test_interaction_pdf_simulation_audit.py` abrange:

1. **Sessão vazia:** não criar PDF falso de reconhecimento de pessoas/objetos.
2. **Navegação abortada / serviço indisponível / Restaurant incompleto:** manter `confirmed_success: False`, `available: False`, contagem `-1` e nenhuma entrega confirmada.
3. **Verbal Interaction parcial:** preservar pergunta sem resposta; não atribuir pontuação nem afirmar correção.
4. **Evidências de Vision sintéticas:** incluir JPEG válido e dez nomes/classes/IDs; só marcar vínculo de procedimento quando aceito explicitamente.
5. **Imagem original indisponível após exportação:** retirar o PDF desatualizado da pasta principal e **arquivar sua cópia** em `stale_reports/` para não perder a última evidência derivada.
6. **Reexportação com imagem disponível:** manter o relatório atual, sem arquivamento desnecessário.
7. **Histórico extenso:** conferir quebra de página sem perder a primeira nem a última transcrição.

## Achado e correção pontual

Foi reproduzido um problema: após remover o JPEG original de uma evidência e exportar novamente, o código anterior não listava o relatório como atual, mas deixava o PDF antigo no diretório principal, onde ele poderia ser confundido com uma evidência válida da exportação mais recente.

**Correção:** quando não há nenhuma imagem válida para um tipo de evidência, um PDF antigo com o nome daquela sessão é movido para a subpasta `stale_reports/`, com identificador único. Não é apagado e não é incluído nos relatórios atuais. **Nenhuma imagem, anotação da Vision ou linha do SQLite é alterada.**

## Execução no Simbionte

Na raiz do repositório:

```bash
python3 -c 'import reportlab, PIL, pypdf; print("PDF dependencies: OK")'
PYTHONPATH=ros2/interaction_pkg python3 -m unittest -q \
  ros2/interaction_pkg/test/test_interaction_pdf_simulation_audit.py
```

Repetir também a suíte completa com as variáveis de cooldown removidas **somente do processo de testes**, mantendo o `.bashrc` e os 1,5 s de produção.

## Limites

- As imagens de teste são **sintéticas**; não comprovam detecções nem o formato dos dados efetivamente enviados pelos outros módulos.
- A pontuação oficial, a impressão/entrega e a legibilidade com evidências reais só podem ser conferidas no NUC com os sensores e a coordenação da competição.
- Não substitui a verificação do regulamento nem as provas físicas.
- Não modifica interfaces ROS 2, máquinas da equipe, scripts de inicialização ou controle de movimento.
