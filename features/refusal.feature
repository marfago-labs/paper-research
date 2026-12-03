Feature: Stopping when arXiv refuses
  As someone whose session sends many requests to arXiv
  I want the plugin to stop at once when arXiv has refused, and say so
  So that a service that is down, or has asked us to stop, isn't asked again and again

  Scenario Outline: Once the API refuses, search and paper send nothing more to it
    Given a workspace just set up by init
    And arXiv refused requests to "export.arxiv.org" a few minutes ago
    When I run arxiv <command>
    Then the command exits with code 1
    And the error mentions "nothing was sent"
    And the error mentions "export.arxiv.org"
    And the error mentions "tell the user"
    And the output does not mention "papers"

    Examples:
      | command                  |
      | search "agent memory"    |
      | paper 2401.00001         |

  Scenario Outline: Once the site refuses, fetch and pdf send nothing more to it, and save nothing
    Given a workspace just set up by init
    And arXiv refused requests to "arxiv.org" a few minutes ago
    When I run arxiv <command>
    Then the command exits with code 1
    And the error mentions "nothing was sent"
    And the error mentions "arxiv.org"
    And the error mentions "tell the user"
    And no paper was saved

    Examples:
      | command           |
      | fetch 2401.00001  |
      | pdf 2401.00001    |

  Scenario: A refusal holds for every folder on the machine, not only the workspace that met it
    Given a workspace just set up by init
    And arXiv refused requests to "export.arxiv.org" a few minutes ago
    When from a folder outside the workspace I run arxiv search "agent memory"
    Then the command exits with code 1
    And the error mentions "nothing was sent"

  Scenario: A wrong id is still reported as a wrong id while the API is refusing
    Given a workspace just set up by init
    And arXiv refused requests to "export.arxiv.org" a few minutes ago
    When I run arxiv paper not-an-id
    Then the command exits with code 2
    And the error mentions "invalid arXiv ID"
