# Next.js dashboard on App Service (MF-074). It holds no secrets: the
# browser calls the control API directly with the user's own token.
resource "azurerm_service_plan" "main" {
  name                = "plan-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  os_type             = "Linux"
  sku_name            = "B1"
  tags                = var.tags
}

resource "azurerm_linux_web_app" "main" {
  name                                           = var.name
  resource_group_name                            = var.resource_group_name
  location                                       = var.location
  service_plan_id                                = azurerm_service_plan.main.id
  https_only                                     = true
  ftp_publish_basic_authentication_enabled       = false
  webdeploy_publish_basic_authentication_enabled = false
  tags                                           = var.tags

  site_config {
    always_on           = true
    minimum_tls_version = "1.2"
    ftps_state          = "Disabled"
    http2_enabled       = true
    app_command_line    = "node server.js"
    application_stack {
      node_version = "22-lts"
    }
  }

  app_settings = {
    HOSTNAME                       = "0.0.0.0"
    SCM_DO_BUILD_DURING_DEPLOYMENT = "false"
    # Read at build time by Next.js; recorded here for reference.
    NEXT_PUBLIC_API_URL = var.api_url
  }
}
