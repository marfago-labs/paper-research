Feature: Searching and looking papers up from any folder, without a way into my files
  As someone who searches from wherever their shell happens to be
  I want a search to work outside my workspace, and never to write where it shouldn't
  So that a stray folder costs me nothing and a result can't overwrite my notes or settings

  Scenario: A search outside the workspace may save its result only as a small file in a temporary folder
    Given a workspace just set up by init
    When arXiv is asked to search and save the result as "found.md" from a folder outside the workspace
    Then the command exits with code 2
    And the error says the file must be in a temporary folder
    And no file was saved there
    When Semantic Scholar is asked to search and save the result as ".mcp.json" from a folder outside the workspace
    Then the command exits with code 2
    And the error says the file must be in a temporary folder
    And no file was saved there

  Scenario: A cache folder that can't be used is reported, not a crash
    Given my cache folder is a file
    When arXiv is asked for a paper from a folder outside the workspace
    Then the command exits with code 1
    And the error says it can't use the cache folder
    And the error has no traceback
