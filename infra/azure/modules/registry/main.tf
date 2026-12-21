# Holds the serving, trainer, API, and MLflow images. The admin user and
# anonymous pulls are off; access is only through role assignments. The
# Basic tier has no private endpoint.
resource "azurerm_container_registry" "main" {
  name                   = var.name
  resource_group_name    = var.resource_group_name
  location               = var.location
  sku                    = "Basic"
  admin_enabled          = false
  anonymous_pull_enabled = false
  tags                   = var.tags
}
