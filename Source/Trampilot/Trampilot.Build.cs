using UnrealBuildTool;

public class Trampilot : ModuleRules
{
	public Trampilot(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

		PublicDependencyModuleNames.AddRange(new string[]
		{
			"Core",
			"CoreUObject",
			"Engine",
			"InputCore",
			"EnhancedInput"
		});

		PrivateDependencyModuleNames.AddRange(new string[]
		{
			"Json",
			"HTTP",
			"AssetRegistry",
			"GeometryCore",
			"MeshDescription",
			"StaticMeshDescription",
			"ProceduralMeshComponent"
		});
	}
}
