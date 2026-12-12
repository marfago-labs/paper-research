Feature: A knowledge graph that stays trustworthy as it grows
  As a reader who adds papers every day
  I want the graph to catch duplicates and refuse bad edits
  So that the connections between papers can be relied on

  Background:
    Given an empty graph

  Scenario: A possible duplicate is held until someone decides, and the decision is remembered
    Given the graph has a dataset "Terminal-Bench"
    And the graph holds a paper "Paper X" with id "paper:2401.00003"
    When I run graph add --type dataset --name "Terminal-Bench Lite" --link-from paper:2401.00003 evaluates-on --source "ARXIV:2401.00003, section 4" --status verified
    Then the command exits with code 3
    And the error mentions "possible duplicates"
    And the error mentions "dataset:terminal-bench"
    And the graph has 0 relations
    When I run graph add --type dataset --name "Terminal-Bench Lite" --distinct "Terminal-Bench" --link-from paper:2401.00003 evaluates-on --source "ARXIV:2401.00003, section 4" --status verified
    Then the command succeeds
    And the graph has the relation "paper:2401.00003" evaluates-on "dataset:terminal-bench-lite"
    When I run graph dupes
    Then the output mentions "no likely duplicates"

  Scenario: An entity is added with all its links in one command, and a wrong link saves nothing
    Given the graph holds a paper "Paper X" with id "paper:2401.00003"
    And the graph has a tool "Gridkit"
    When I run graph add --type model --name "Vexel-7B" --link-from paper:2401.00003 proposes --link-to uses Gridkit --source "ARXIV:2401.00003, Table 2" --source "ARXIV:2401.00003, section 3" --status verified --status inferred
    Then the command succeeds
    And the graph has the relation "paper:2401.00003" proposes "model:vexel-7b"
    And the relation "model:vexel-7b" uses "tool:gridkit" is inferred from "ARXIV:2401.00003, section 3"
    When I run graph add --type model --name "Vexel-13B" --link-from paper:2401.00003 proposes --link-from paper:2401.00003 cites --source "ARXIV:2401.00003, Table 2" --source "ARXIV:2401.00003, section 3" --status verified --status inferred
    Then the command exits with code 1
    And the error mentions "can't link paper:2401.00003 cites model:vexel-13b"
    And the graph has 2 relations

  Scenario: What a paper's extraction holds can be listed, so what is missing shows, and each model version is its own entity
    Given the graph holds a paper "Paper X" with id "paper:2401.00003"
    When I run graph add --type model --name "Qwen3-32B" --link-from paper:2401.00003 uses --source "ARXIV:2401.00003, Table 2" --status verified
    Then the command succeeds
    # Two sizes of one model differ only in a size, so the second is added without a question.
    When I run graph add --type model --name "Qwen3-235B" --link-from paper:2401.00003 uses --source "ARXIV:2401.00003, Table 2" --status verified
    Then the command succeeds
    When I run graph neighbours "Paper X"
    Then the output mentions "Qwen3-32B"
    And the output mentions "Qwen3-235B"
    And the output does not mention "Llama"
    When I run graph add --type model --name "Llama-3-8B" --link-from paper:2401.00003 uses --source "ARXIV:2401.00003, Table 2" --status verified
    Then the command succeeds
    When I run graph neighbours "Paper X"
    Then the output mentions "Llama-3-8B"

  Scenario: What the graph holds can be listed by type or by paper without a name to search for
    Given the graph holds a paper "Paper X" with id "paper:2401.00003"
    And the graph holds a paper "Paper Y" with id "paper:2401.00004"
    When I run graph add --type dataset --name "Terminal-Bench Lite" --link-from paper:2401.00003 evaluates-on --source "ARXIV:2401.00003, section 4" --status verified
    Then the command succeeds
    When I run graph link paper:2401.00004 evaluates-on "Terminal-Bench Lite" --source "ARXIV:2401.00004, section 5" --status verified
    Then the command succeeds
    When I run graph list
    Then the output mentions "dataset: 1"
    When I run graph list --type dataset
    Then the output mentions "Terminal-Bench Lite  [2 papers]"
    When I run graph list --paper "Paper X"
    Then the output mentions "dataset:terminal-bench-lite"
    And the output does not mention "Paper Y"

  Scenario: A paper that only another paper builds on is still listed as not extracted, and its links point at it
    Given the graph holds a paper "Paper X" with id "paper:2401.00003"
    And the graph holds a paper "Paper Y" with id "paper:2401.00004"
    When I run graph link paper:2401.00004 builds-on paper:2401.00003 --source "ARXIV:2401.00004, section 2" --status verified
    Then the command succeeds
    When I run graph islands
    Then the output mentions "paper:2401.00003"
    When I run graph neighbours "Paper X"
    Then the output mentions "<- builds-on <- Paper Y"
    And the output does not mention "->"

  Scenario: Papers with different arXiv ids are added without asking, a similar title with none is still held, and the same id with a version is refused
    Given the graph holds a paper "A Survey on Query Planning" with id "paper:2411.00001"
    When I run graph add --type paper --name "Judging Query Planning" --slug 2306.00002 --no-authors "test"
    Then the command succeeds
    When I run graph dupes
    Then the output mentions "no likely duplicates"
    When I run graph add --type paper --name "A Survey on Query Plannings" --no-authors "test"
    Then the command exits with code 3
    And the error mentions "paper:2411.00001"
    When I run graph add --type paper --name "Survey of Query Planning" --id arxiv=2411.00001v2 --no-authors "test"
    Then the command exits with code 1
    And the error mentions "same id (arxiv)"

  Scenario: Validation lists a link that needs fixing without blocking the graph, and passes once it is fixed
    Given the graph holds a paper "Paper X" with id "paper:2401.00003"
    And the graph holds a paper "Paper N" with id "paper:2401.00004"
    And every paper in the graph has the author "Ann Lee"
    And a verified link "paper:2401.00003" related-to "paper:2401.00004" has the source "Same group"
    When I run graph validate
    Then the command fails
    And the output mentions "found 1 verified or reported link with no document it was checked against"
    And the output mentions "unlink it and link it again"
    When I run graph stats
    Then the command succeeds
    When I run graph unlink paper:2401.00003 related-to paper:2401.00004
    And I run graph link paper:2401.00003 related-to paper:2401.00004 --source "Same group" --status inferred
    And I run graph validate
    Then the command succeeds
    And the output mentions "OK: 3 entities, 3 relations"

  Scenario: A result a survey quotes is recorded as reported, and becomes verified once the original study is checked
    Given the graph holds a paper "Survey" with id "paper:2401.00009"
    And the graph holds a paper "Original study" with id "paper:2401.00003"
    And every paper in the graph has the author "Ann Lee"
    When I run graph add --type dataset --name "Dataset D" --link-from paper:2401.00003 evaluates-on --source "ARXIV:2401.00009, Table 2, quoting ARXIV:2401.00003" --status reported
    Then the command succeeds
    And the relation "paper:2401.00003" evaluates-on "dataset:dataset-d" is reported from "ARXIV:2401.00009, Table 2, quoting ARXIV:2401.00003"
    When I run graph link paper:2401.00003 evaluates-on dataset:dataset-d --source "ARXIV:2401.00003, section 4" --status verified
    Then the output mentions "upgraded paper:2401.00003 evaluates-on dataset:dataset-d from reported to verified"
    When I run graph link paper:2401.00003 evaluates-on dataset:dataset-d --source "ARXIV:2401.00009, Table 2" --status reported
    Then the output mentions "already linked"
    And the relation "paper:2401.00003" evaluates-on "dataset:dataset-d" is verified from "ARXIV:2401.00003, section 4"
    When I run graph validate
    Then the command succeeds
    And the output mentions "OK: 4 entities, 3 relations"

  Scenario: Citation counts are saved with their date, shown in search, and not asked for again until due
    Given the graph holds a paper "Paper A" with id "paper:2611.00001"
    When I run graph standing-due research/due.txt
    Then the output mentions "1 paper due"
    And the file "research/due.txt" contains "ARXIV:2611.00001"
    Given Semantic Scholar's batch output in "s2.json" gives ARXIV:2611.00001 42 citations
    When I run graph standing s2.json
    Then the command succeeds
    And the paper "paper:2611.00001" has 42 citations checked today
    When I run graph search 2611.00001
    Then the output mentions "42 citations, checked"
    When I run graph standing-due research/due.txt
    Then the output mentions "no papers due"

  Scenario: A paper Semantic Scholar knows under another id gets its counts only once its Semantic Scholar id is set
    Given the graph holds a paper "ReAct" with id "paper:2210.03629"
    And Semantic Scholar's batch output in "s2.json" has no record of ARXIV:2210.03629
    When I run graph standing s2.json
    Then the command succeeds
    And the output mentions "1 without citation data"
    And the output mentions "paper:2210.03629  ReAct"
    Given Semantic Scholar's title match in "match.json" is the paper S2REACT with 1500 citations
    When I run graph standing match.json
    Then the output mentions "0 papers updated"
    And the output mentions "1 record matched no paper in the graph"
    When I run graph update paper:2210.03629 --id s2=S2REACT
    And I run graph standing match.json
    Then the output mentions "1 paper updated"
    And the paper "paper:2210.03629" has 1500 citations checked today

  Scenario: A paper with no author to record says why, and then passes validation
    Given the graph holds a paper "Anonymous submission" with id "paper:2401.00005"
    When I run graph validate
    Then the command fails
    And the output mentions "found 1 paper with no authors"
    And the output mentions "say why with update --no-authors REASON"
    When I run graph update paper:2401.00005 --no-authors "anonymous submission under review"
    Then the command succeeds
    When I run graph validate
    Then the command succeeds
    And the output mentions "1 paper with a reason instead of authors"

  Scenario: A report by a large team can be recorded with its lab and its leads, with no author for each member
    Given the graph holds a paper "Technical report" with id "paper:2401.00006"
    When I run graph add --type organisation --name "Example Lab" --link-from paper:2401.00006 authored-by --source "Semantic Scholar" --status verified
    And I run graph add --type author --name "Ann Lee" --link-from paper:2401.00006 authored-by --source "Semantic Scholar" --status verified
    And I run graph validate
    Then the command succeeds
    And the output mentions "OK: 3 entities"

  Scenario Outline: Names that differ only in a size or a version are added without asking, and any other difference is still held
    Given the graph has a <type> "<existing>"
    And the graph holds a paper "Paper X" with id "paper:2401.00003"
    When I run graph add --type <type> --name "<new>" --link-from paper:2401.00003 uses --source "ARXIV:2401.00003, Table 2" --status verified
    Then the command <result>

    Examples:
      | type    | existing         | new                       | result                                                |
      | model   | Llama-3.2-1B     | Llama-3.2-3B              | succeeds                                              |
      | model   | Llama-3.2-3B     | Llama-3.2-8B              | succeeds                                              |
      | model   | Mixtral-8x7B     | Mixtral-8x22B             | succeeds                                              |
      | model   | GPT-4            | GPT-5                     | succeeds                                              |
      | model   | GPT-4            | GPT-4o                    | exits with code 3                                     |
      | model   | Llama-3.2-1B     | Llama-3.2-1B-Instruct     | exits with code 3                                     |
      | model   | Llama 8B         | Llama 8.0B                | exits with code 3                                     |
      | model   | Llama 3          | Llama Three               | exits with code 3                                     |
      | dataset | MMLU 5-shot      | MMLU 0-shot               | exits with code 3                                     |

  Scenario: Two tools whose ids conflict are added without asking when only the name is similar, and asked about when the name is the same
    Given the graph holds a paper "Paper X" with id "paper:2401.00003"
    When I run graph add --type tool --name "Gridwalk" --id github=org/gridwalk --link-from paper:2401.00003 proposes --source "ARXIV:2401.00003, §3" --status verified
    Then the command succeeds
    When I run graph add --type tool --name "Gridwalker" --id github=org/gridwalker --link-from paper:2401.00003 proposes --source "ARXIV:2401.00003, §3" --status verified
    Then the command succeeds
    When I run graph add --type tool --name "Gridwalk" --id github=other/gridwalk --link-from paper:2401.00003 proposes --source "ARXIV:2401.00003, §3" --status verified
    Then the command exits with code 3
    And the error mentions "different github id"

  Scenario: Authors with different Semantic Scholar ids are still asked about, as one person can have two profiles
    Given the graph holds a paper "Paper X" with id "paper:2401.00003"
    When I run graph add --type author --name "Wei Zhang" --id s2=300000001 --link-from paper:2401.00003 authored-by --source "Semantic Scholar" --status verified
    Then the command succeeds
    When I run graph add --type author --name "Wei Zheng" --id s2=300000002 --link-from paper:2401.00003 authored-by --source "Semantic Scholar" --status verified
    Then the command exits with code 3
    And the error mentions "similar name"
