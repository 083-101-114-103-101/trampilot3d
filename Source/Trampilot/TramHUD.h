#pragma once

#include "CoreMinimal.h"
#include "GameFramework/HUD.h"
#include "TramHUD.generated.h"

/** Minimal driver display drawn with the canvas: speed, controller, doors, next stop, score and messages. */
UCLASS()
class TRAMPILOT_API ATramHUD : public AHUD
{
	GENERATED_BODY()

public:
	virtual void DrawHUD() override;

private:
	float SmoothedFrameTime = 1.0f / 60.0f;
	TWeakObjectPtr<class ATrampilotWeather> Weather;
};
