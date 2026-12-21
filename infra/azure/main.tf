# Hosted MLOPs infrastructure (MF-071). Design: docs/azure-architecture.md.
# Everything lives in one resource group so teardown removes every charge.

data "azurerm_client_config" "current" {}

resource "random_string" "suffix" {
  length  = 6
  special = false
  upper   = false
}

locals {
  # Registry, storage, vault, and web names must be globally unique.
  unique = "${var.name}${random_string.suffix.result}"
  tags   = { project = "mlops-platform", managed-by = "terraform" }
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${var.name}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${var.name}"
  resource_group_name = azurerm_resource_group.main.name
  location            = var.location
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 1 # caps ingestion cost
  tags                = local.tags
}

module "network" {
  source              = "./modules/network"
  name                = var.name
  resource_group_name = azurerm_resource_group.main.name
  location            = var.location
  tags                = local.tags
}

module "registry" {
  source              = "./modules/registry"
  name                = "acr${local.unique}"
  resource_group_name = azurerm_resource_group.main.name
  location            = var.location
  tags                = local.tags
}

module "data" {
  source                    = "./modules/data"
  name                      = var.name
  unique_name               = local.unique
  resource_group_name       = azurerm_resource_group.main.name
  location                  = var.location
  tenant_id                 = data.azurerm_client_config.current.tenant_id
  operator_object_id        = data.azurerm_client_config.current.object_id
  operator_ip_ranges        = var.operator_ip_ranges
  postgres_password_version = var.postgres_password_version
  database_subnet_id        = module.network.database_subnet_id
  endpoints_subnet_id       = module.network.endpoints_subnet_id
  postgres_dns_zone_id      = module.network.postgres_dns_zone_id
  blob_dns_zone_id          = module.network.blob_dns_zone_id
  vault_dns_zone_id         = module.network.vault_dns_zone_id
  tags                      = local.tags

  # Private DNS must be linked before servers register in it.
  depends_on = [module.network]
}

module "aks" {
  source                     = "./modules/aks"
  name                       = var.name
  resource_group_name        = azurerm_resource_group.main.name
  location                   = var.location
  subnet_id                  = module.network.aks_subnet_id
  node_size                  = var.node_size
  node_count                 = var.node_count
  operator_ip_ranges         = var.operator_ip_ranges
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id
  registry_id                = module.registry.id
  artifacts_container_id     = module.data.artifacts_container_id
  key_vault_id               = module.data.key_vault_id
  tags                       = local.tags
}

module "web" {
  source              = "./modules/web"
  name                = "web-${local.unique}"
  resource_group_name = azurerm_resource_group.main.name
  location            = var.location
  api_url             = var.api_url
  tags                = local.tags
}

module "cicd" {
  source              = "./modules/cicd"
  name                = var.name
  resource_group_name = azurerm_resource_group.main.name
  location            = var.location
  github_repository   = var.github_repository
  registry_id         = module.registry.id
  tags                = local.tags
}

resource "azurerm_consumption_budget_resource_group" "main" {
  name              = "budget-${var.name}"
  resource_group_id = azurerm_resource_group.main.id
  amount            = var.monthly_budget_usd
  time_grain        = "Monthly"

  time_period {
    start_date = var.budget_start_date
  }

  dynamic "notification" {
    for_each = [50, 80, 100]
    content {
      enabled        = true
      threshold      = notification.value
      operator       = "GreaterThanOrEqualTo"
      threshold_type = "Actual"
      contact_emails = var.budget_alert_emails
    }
  }
}
