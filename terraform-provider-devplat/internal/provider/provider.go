// Package provider implements the DevPlat Terraform provider with terraform-plugin-framework.
package provider

import (
	"context"
	"os"

	"github.com/hashicorp/terraform-plugin-framework/datasource"
	"github.com/hashicorp/terraform-plugin-framework/provider"
	"github.com/hashicorp/terraform-plugin-framework/provider/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/types"
)

type devplatProvider struct{ version string }

type providerModel struct {
	Endpoint types.String `tfsdk:"endpoint"`
	Token    types.String `tfsdk:"token"`
}

// New returns a provider factory.
func New(version string) func() provider.Provider {
	return func() provider.Provider { return &devplatProvider{version: version} }
}

func (p *devplatProvider) Metadata(_ context.Context, _ provider.MetadataRequest, resp *provider.MetadataResponse) {
	resp.TypeName = "devplat"
	resp.Version = p.version
}

func (p *devplatProvider) Schema(_ context.Context, _ provider.SchemaRequest, resp *provider.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "Manage DevPlat projects.",
		Attributes: map[string]schema.Attribute{
			"endpoint": schema.StringAttribute{Optional: true, Description: "API base URL. Defaults to PLATFORM_URL, then http://127.0.0.1:8088."},
			"token":    schema.StringAttribute{Optional: true, Sensitive: true, Description: "API token. Defaults to PLATFORM_TOKEN."},
		},
	}
}

func (p *devplatProvider) Configure(ctx context.Context, req provider.ConfigureRequest, resp *provider.ConfigureResponse) {
	var cfg providerModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &cfg)...)
	if resp.Diagnostics.HasError() {
		return
	}
	endpoint := firstNonEmpty(cfg.Endpoint.ValueString(), os.Getenv("PLATFORM_URL"), "http://127.0.0.1:8088")
	token := firstNonEmpty(cfg.Token.ValueString(), os.Getenv("PLATFORM_TOKEN"))
	if token == "" {
		resp.Diagnostics.AddError("Missing API token", "Set the provider's token argument or the PLATFORM_TOKEN environment variable.")
		return
	}
	c := NewClient(endpoint, token)
	resp.ResourceData = c
	resp.DataSourceData = c
}

func (p *devplatProvider) Resources(_ context.Context) []func() resource.Resource {
	return []func() resource.Resource{NewProjectResource}
}

func (p *devplatProvider) DataSources(_ context.Context) []func() datasource.DataSource { return nil }

func firstNonEmpty(v ...string) string {
	for _, s := range v {
		if s != "" {
			return s
		}
	}
	return ""
}
