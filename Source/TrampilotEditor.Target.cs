using UnrealBuildTool;
using System.Collections.Generic;

public class TrampilotEditorTarget : TargetRules
{
	public TrampilotEditorTarget(TargetInfo Target) : base(Target)
	{
		Type = TargetType.Editor;
		DefaultBuildSettings = BuildSettingsVersion.Latest;
		IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
		ExtraModuleNames.Add("Trampilot");
	}
}
