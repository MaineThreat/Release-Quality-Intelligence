package provider

import (
	"context"
	"fmt"

	"github.com/hashicorp/terraform-plugin-framework/path"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringdefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/types"
)

// DefaultTier must equal the spec's ProjectCreate.tier default; contract_test.go checks it.
const DefaultTier = "free"

var (
	_ resource.Resource                 = &projectResource{}
	_ resource.ResourceWithImportState  = &projectResource{}
	_ resource.ResourceWithUpgradeState = &projectResource{}
)

type projectResource struct{ client *Client }

type projectModel struct {
	ID          types.String `tfsdk:"id"`
	Name        types.String `tfsdk:"name"`
	Region      types.String `tfsdk:"region"`
	Tier        types.String `tfsdk:"tier"`
	Description types.String `tfsdk:"description"`
	CreatedAt   types.String `tfsdk:"created_at"`
}

// NewProjectResource is the devplat_project resource factory.
func NewProjectResource() resource.Resource { return &projectResource{} }

func (r *projectResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_project"
}

func (r *projectResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Version:     1, // v0 called the tier attribute "plan"; UpgradeState migrates it.
		Description: "A DevPlat project.",
		Attributes: map[string]schema.Attribute{
			"id": schema.StringAttribute{Computed: true, Description: "Project ID (prj_...).",
				PlanModifiers: []planmodifier.String{stringplanmodifier.UseStateForUnknown()}},
			"name": schema.StringAttribute{Required: true, Description: "Unique name: 3-40 lowercase letters, digits and hyphens."},
			"region": schema.StringAttribute{Required: true, Description: "us-east, eu-west or ap-south. Changing it replaces the project.",
				PlanModifiers: []planmodifier.String{stringplanmodifier.RequiresReplace()}},
			"tier": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString(DefaultTier),
				Description: "free or pro. Defaults to free, as in the API."},
			"description": schema.StringAttribute{Optional: true, Description: "Up to 200 characters."},
			"created_at": schema.StringAttribute{Computed: true,
				PlanModifiers: []planmodifier.String{stringplanmodifier.UseStateForUnknown()}},
		},
	}
}

func (r *projectResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	if req.ProviderData == nil {
		return
	}
	c, ok := req.ProviderData.(*Client)
	if !ok {
		resp.Diagnostics.AddError("Unexpected provider data", fmt.Sprintf("got %T", req.ProviderData))
		return
	}
	r.client = c
}

// fromAPI copies an API project into the model. The API has no way to store "no description" on update other than
// the empty string, so "" and null both mean "unset" here (see docs/platform/exploratory-charters.md, finding X-4).
func fromAPI(p *Project, m *projectModel) {
	m.ID = types.StringValue(p.ID)
	m.Name = types.StringValue(p.Name)
	m.Region = types.StringValue(p.Region)
	m.Tier = types.StringValue(p.Tier)
	m.CreatedAt = types.StringValue(p.CreatedAt)
	if p.Description == nil || *p.Description == "" {
		m.Description = types.StringNull()
	} else {
		m.Description = types.StringValue(*p.Description)
	}
}

func (r *projectResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var plan projectModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	if resp.Diagnostics.HasError() {
		return
	}
	body := map[string]any{"name": plan.Name.ValueString(), "region": plan.Region.ValueString(), "tier": plan.Tier.ValueString()}
	if !plan.Description.IsNull() {
		body["description"] = plan.Description.ValueString()
	}
	p, err := r.client.Create(ctx, body)
	if err != nil {
		resp.Diagnostics.AddError("Could not create project", err.Error())
		return
	}
	fromAPI(p, &plan)
	resp.Diagnostics.Append(resp.State.Set(ctx, &plan)...)
}

func (r *projectResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var state projectModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	p, err := r.client.Get(ctx, state.ID.ValueString())
	if IsNotFound(err) {
		resp.State.RemoveResource(ctx) // deleted outside Terraform: plan will recreate it
		return
	}
	if err != nil {
		resp.Diagnostics.AddError("Could not read project", err.Error())
		return
	}
	fromAPI(p, &state)
	resp.Diagnostics.Append(resp.State.Set(ctx, &state)...)
}

func (r *projectResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	var plan, state projectModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	body := map[string]any{}
	if !plan.Name.Equal(state.Name) {
		body["name"] = plan.Name.ValueString()
	}
	if !plan.Tier.Equal(state.Tier) {
		body["tier"] = plan.Tier.ValueString()
	}
	if !plan.Description.Equal(state.Description) {
		body["description"] = plan.Description.ValueString() // null -> "" clears it
	}
	p, err := r.client.Update(ctx, state.ID.ValueString(), body)
	if err != nil {
		resp.Diagnostics.AddError("Could not update project", err.Error())
		return
	}
	fromAPI(p, &plan)
	resp.Diagnostics.Append(resp.State.Set(ctx, &plan)...)
}

func (r *projectResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var state projectModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	if err := r.client.Delete(ctx, state.ID.ValueString()); err != nil && !IsNotFound(err) {
		resp.Diagnostics.AddError("Could not delete project", err.Error())
	}
}

func (r *projectResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	resource.ImportStatePassthroughID(ctx, path.Root("id"), req, resp)
}
