# GitHub Actions signs in with OIDC, so no cloud secret is stored in GitHub.
# It can only push images; an operator deploys them, because the AKS API
# server accepts connections from operator addresses only. Only jobs in the repository's "azure" environment can use this identity.
resource "azurerm_user_assigned_identity" "github" {
  name                = "id-${var.name}-github"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "github" {
  name                      = "github-azure-environment"
  user_assigned_identity_id = azurerm_user_assigned_identity.github.id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = "https://token.actions.githubusercontent.com"
  subject                   = "repo:${var.github_repository}:environment:azure"
}

resource "azurerm_role_assignment" "push" {
  scope                = var.registry_id
  role_definition_name = "AcrPush"
  principal_id         = azurerm_user_assigned_identity.github.principal_id
}
