# PostgreSQL, Blob Storage, and Key Vault (MF-073).

# The password is ephemeral: it goes to PostgreSQL and Key Vault through
# write-only arguments and is never stored in Terraform state. Both are sent
# again only when postgres_password_version increases.
ephemeral "random_password" "postgres" {
  length  = 32
  special = false # safe inside a connection URL
}

resource "azurerm_postgresql_flexible_server" "main" {
  name                              = "psql-${var.unique_name}"
  resource_group_name               = var.resource_group_name
  location                          = var.location
  version                           = "16"
  sku_name                          = "B_Standard_B1ms"
  storage_mb                        = 32768
  delegated_subnet_id               = var.database_subnet_id
  private_dns_zone_id               = var.postgres_dns_zone_id
  public_network_access_enabled     = false
  administrator_login               = "mlopsadmin"
  administrator_password_wo         = ephemeral.random_password.postgres.result
  administrator_password_wo_version = var.postgres_password_version
  # Point-in-time restore for the last 7 days.
  backup_retention_days = 7
  tags                  = var.tags

  lifecycle {
    ignore_changes  = [zone]
    prevent_destroy = false # demo environment: teardown must stay possible
  }
}

resource "azurerm_postgresql_flexible_server_database" "main" {
  for_each  = toset(["mlflow", "platform"])
  name      = each.value
  server_id = azurerm_postgresql_flexible_server.main.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

resource "azurerm_storage_account" "main" {
  name                            = "st${var.unique_name}"
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  shared_access_key_enabled       = false
  public_network_access           = "Disabled"
  allow_nested_items_to_be_public = false

  # Belt and braces with public access off: no network is allowed by default.
  network_rules {
    default_action = "Deny"
    bypass         = ["AzureServices"] # Azure Backup and monitoring
  }
  tags = var.tags

  blob_properties {
    versioning_enabled = true
    delete_retention_policy {
      days = 7
    }
    container_delete_retention_policy {
      days = 7
    }
  }
}

resource "azurerm_storage_container" "artifacts" {
  name                  = "mlflow-artifacts"
  storage_account_id    = azurerm_storage_account.main.id
  container_access_type = "private"
}

resource "azurerm_key_vault" "main" {
  name                       = "kv-${var.unique_name}"
  resource_group_name        = var.resource_group_name
  location                   = var.location
  tenant_id                  = var.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  soft_delete_retention_days = 7
  purge_protection_enabled   = false # allows a clean teardown
  tags                       = var.tags

  # Pods use the private endpoint; only operators' addresses reach it publicly.
  network_acls {
    bypass         = "None"
    default_action = "Deny"
    ip_rules       = var.operator_ip_ranges
  }
}

resource "azurerm_role_assignment" "operator_secrets" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = var.operator_object_id
}

resource "azurerm_key_vault_secret" "postgres_password" {
  name             = "postgres-password"
  key_vault_id     = azurerm_key_vault.main.id
  value_wo         = ephemeral.random_password.postgres.result
  value_wo_version = var.postgres_password_version
  depends_on       = [azurerm_role_assignment.operator_secrets]
}

locals {
  endpoints = {
    blob  = { id = azurerm_storage_account.main.id, sub = "blob", zone = var.blob_dns_zone_id }
    vault = { id = azurerm_key_vault.main.id, sub = "vault", zone = var.vault_dns_zone_id }
  }
}

resource "azurerm_private_endpoint" "main" {
  for_each            = local.endpoints
  name                = "pe-${each.key}"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.endpoints_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-${each.key}"
    private_connection_resource_id = each.value.id
    subresource_names              = [each.value.sub]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [each.value.zone]
  }
}
