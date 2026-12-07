package provider

import (
	"context"

	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/types"
)

// Schema v0 shipped an attribute called "plan" before the API renamed it to "tier" (API 0.9 -> 1.0, a breaking
// change). Existing state files still say "plan"; this upgrader rewrites them so users upgrading the provider get an
// empty plan instead of an error or a forced replacement.

type projectModelV0 struct {
	ID          types.String `tfsdk:"id"`
	Name        types.String `tfsdk:"name"`
	Region      types.String `tfsdk:"region"`
	Plan        types.String `tfsdk:"plan"`
	Description types.String `tfsdk:"description"`
	CreatedAt   types.String `tfsdk:"created_at"`
}

func schemaV0() *schema.Schema {
	return &schema.Schema{Attributes: map[string]schema.Attribute{
		"id":          schema.StringAttribute{Computed: true},
		"name":        schema.StringAttribute{Required: true},
		"region":      schema.StringAttribute{Required: true},
		"plan":        schema.StringAttribute{Optional: true, Computed: true},
		"description": schema.StringAttribute{Optional: true},
		"created_at":  schema.StringAttribute{Computed: true},
	}}
}

// upgradeV0 is a pure function so it can be unit-tested without Terraform.
func upgradeV0(old projectModelV0) projectModel {
	tier := old.Plan
	if tier.IsNull() || tier.IsUnknown() || tier.ValueString() == "" {
		tier = types.StringValue(DefaultTier)
	}
	return projectModel{ID: old.ID, Name: old.Name, Region: old.Region, Tier: tier, Description: old.Description, CreatedAt: old.CreatedAt}
}

func (r *projectResource) UpgradeState(_ context.Context) map[int64]resource.StateUpgrader {
	return map[int64]resource.StateUpgrader{
		0: {
			PriorSchema: schemaV0(),
			StateUpgrader: func(ctx context.Context, req resource.UpgradeStateRequest, resp *resource.UpgradeStateResponse) {
				var old projectModelV0
				resp.Diagnostics.Append(req.State.Get(ctx, &old)...)
				if resp.Diagnostics.HasError() {
					return
				}
				m := upgradeV0(old)
				resp.Diagnostics.Append(resp.State.Set(ctx, &m)...)
			},
		},
	}
}
