terraform {
  required_version = ">= 1.11.0" # write-only arguments

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.16"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.7"
    }
  }

  # State is remote and locked in a storage account that is created once by
  # hand (docs/azure-deployment.md). Values come from backend.hcl.
  backend "azurerm" {}
}

provider "azurerm" {
  features {
    key_vault {
      purge_soft_delete_on_destroy = false
    }
  }
  subscription_id = var.subscription_id
  # Use Microsoft Entra ID for blob access; shared keys are disabled.
  storage_use_azuread = true
}
