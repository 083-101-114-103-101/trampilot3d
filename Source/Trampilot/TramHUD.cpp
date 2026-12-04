#include "TramHUD.h"

#include "TramPawn.h"
#include "TrampilotWeather.h"

#include "EngineUtils.h"

#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/Font.h"

void ATramHUD::DrawHUD()
{
	Super::DrawHUD();

	const ATramPawn* Tram = Cast<ATramPawn>(GetOwningPawn());
	if (!Tram || !Canvas || !GEngine)
	{
		return;
	}
	static const bool bNoHUD = FParse::Param(FCommandLine::Get(), TEXT("NoHUD"));   // for clean screenshots
	if (bNoHUD)
	{
		return;
	}
	SmoothedFrameTime = FMath::Lerp(SmoothedFrameTime, RenderDelta, 0.05f);

	UFont* Big = GEngine->GetLargeFont();
	UFont* Small = GEngine->GetSmallFont();
	const float S = FMath::Max(1.0f, Canvas->ClipY / 1080.0f);
	const FLinearColor White(1.0f, 1.0f, 1.0f);
	const FLinearColor Muted(0.75f, 0.78f, 0.82f);
	const FLinearColor Warn(1.0f, 0.55f, 0.2f);
	const FLinearColor Good(0.45f, 0.9f, 0.5f);

	// --- Driver panel (top left) ---
	const float X = 24.0f * S;
	float Y = 24.0f * S;
	DrawRect(FLinearColor(0.0f, 0.0f, 0.0f, 0.55f), X - 12.0f * S, Y - 10.0f * S, 470.0f * S, 294.0f * S);

	DrawText(FString::Printf(TEXT("Line %s  >  %s"), *Tram->GetLineName(), *Tram->GetDestinationName()), White, X, Y, Big, 1.1f * S);
	Y += 34.0f * S;

	const double Kmh = Tram->GetSpeedKmh();
	const double Limit = Tram->GetSpeedLimitKmh();
	DrawText(FString::Printf(TEXT("%3.0f km/h"), Kmh), Kmh > Limit + 2.0 ? Warn : White, X, Y, Big, 2.0f * S);
	Y += 54.0f * S;
	double Ahead = 0.0;
	const double Next = Tram->GetNextSpeedLimitKmh(Ahead);
	DrawText(Ahead > 0.0 && Next < Limit
		? FString::Printf(TEXT("Limit %.0f km/h, %.0f in %.0f m"), Limit, Next, Ahead)
		: FString::Printf(TEXT("Limit %.0f km/h"), Limit), White, X, Y, Big, 0.8f * S);
	Y += 24.0f * S;

	FString ControllerText;
	FLinearColor ControllerColor = White;
	const float C = Tram->GetControllerPosition();
	if (Tram->IsEmergencyBraking())
	{
		ControllerText = Tram->GetSpeedKmh() < 0.1 ? TEXT("EMERGENCY BRAKE (press X)") : TEXT("EMERGENCY BRAKE");
		ControllerColor = Warn;
	}
	else if (C > 0.01f)
	{
		ControllerText = FString::Printf(TEXT("POWER %3.0f%%"), C * 100.0f);
		ControllerColor = Good;
	}
	else if (C < -0.01f)
	{
		ControllerText = FString::Printf(TEXT("BRAKE %3.0f%%"), -C * 100.0f);
		ControllerColor = Warn;
	}
	else
	{
		ControllerText = TEXT("NEUTRAL");
	}
	DrawText(TEXT("Controller: ") + ControllerText, ControllerColor, X, Y, Big, 0.9f * S);
	Y += 28.0f * S;

	// controller bar: brake on the left, power on the right
	const float BarW = 420.0f * S, BarH = 10.0f * S, Mid = X + BarW * 0.5f;
	DrawRect(FLinearColor(0.2f, 0.2f, 0.2f, 0.9f), X, Y, BarW, BarH);
	if (C > 0.0f) { DrawRect(Good, Mid, Y, BarW * 0.5f * C, BarH); }
	if (C < 0.0f) { DrawRect(Warn, Mid + BarW * 0.5f * C, Y, -BarW * 0.5f * C, BarH); }
	DrawRect(White, Mid - 1.0f, Y - 3.0f * S, 2.0f, BarH + 6.0f * S);
	Y += 22.0f * S;

	DrawText(Tram->AreDoorsOpen() ? TEXT("Doors: OPEN") : TEXT("Doors: closed"), Tram->AreDoorsOpen() ? Warn : Muted, X, Y, Big, 0.9f * S);
	Y += 28.0f * S;

	if (Tram->HasNextStop())
	{
		const double D = Tram->GetDistanceToNextStop();
		const FString Where = D >= 0.0 ? FString::Printf(TEXT("in %.0f m"), D) : FString::Printf(TEXT("%.0f m past the mark"), -D);
		DrawText(FString::Printf(TEXT("Next stop: %s  %s"), *Tram->GetNextStopName(), *Where), White, X, Y, Big, 0.9f * S);
	}
	else
	{
		DrawText(TEXT("No more stops on this track"), Muted, X, Y, Big, 0.9f * S);
	}
	Y += 28.0f * S;
	DrawText(FString::Printf(TEXT("Score: %d"), Tram->GetScore()), Muted, X, Y, Big, 0.9f * S);
	Y += 28.0f * S;
	// what the tram feels: the slope under it, how many are aboard, and whether the wheels hold on the rails
	DrawText(FString::Printf(TEXT("Slope %+.0f per mille   %d aboard   %.0f V   %s"), Tram->GetGradePermille(), Tram->GetPassengers(), Tram->GetLineVoltage(),
		Tram->IsSliding() ? TEXT("WHEELS SLIPPING") : Tram->IsSanding() ? TEXT("SANDING") : TEXT("")), Tram->IsSliding() ? FLinearColor(1.0f, 0.55f, 0.1f) : Muted, X, Y, Big, 0.9f * S);
	Y += 28.0f * S;
	// energy this shift: drawn from the line, and fed back by the electric brake
	DrawText(FString::Printf(TEXT("Energy %.1f kWh used, %.1f kWh fed back"), Tram->GetEnergyUsedKWh(), Tram->GetEnergyFedBackKWh()), Muted, X, Y, Big, 0.9f * S);

	// --- Messages (centre top) ---
	const double Now = Tram->GetGameTime();
	float MY = 30.0f * S;
	for (const FTramMessage& Message : Tram->GetMessages())
	{
		const double Age = Now - Message.Time;
		if (Age > 8.0)
		{
			continue;
		}
		FLinearColor Color = Message.bWarning ? Warn : White;
		Color.A = Age > 6.0 ? float(1.0 - (Age - 6.0) / 2.0) : 1.0f;
		float W = 0.0f, H = 0.0f;
		GetTextSize(Message.Text, W, H, Big, 0.95f * S);
		DrawText(Message.Text, Color, (Canvas->ClipX - W) * 0.5f, MY, Big, 0.95f * S);
		MY += H + 6.0f * S;
	}

	// --- Controls help (bottom left) ---
	DrawText(TEXT("W/S controller   X neutral   Space emergency brake   O doors   V vigilance   B bell   C camera   T time of day   R change direction at the end"),
		Muted, X, Canvas->ClipY - 36.0f * S, Small, 1.2f * S);
	DrawText(TEXT("City data: Stadt Zuerich (CC0) | (c) OpenStreetMap contributors"), Muted, Canvas->ClipX - 430.0f * S, Canvas->ClipY - 36.0f * S, Small, 1.0f * S);

	// --- Weather (top right) ---
	if (!Weather.IsValid())
	{
		for (TActorIterator<ATrampilotWeather> It(GetWorld()); It; ++It)
		{
			Weather = *It;
			break;
		}
	}
	if (Weather.IsValid())
	{
		const FString Summary = Weather->GetSummary();
		float W = 0.0f, H = 0.0f;
		GetTextSize(Summary, W, H, Big, 0.85f * S);
		DrawRect(FLinearColor(0.0f, 0.0f, 0.0f, 0.45f), Canvas->ClipX - W - 36.0f * S, 16.0f * S, W + 24.0f * S, H + 12.0f * S);
		DrawText(Summary, White, Canvas->ClipX - W - 24.0f * S, 22.0f * S, Big, 0.85f * S);
	}
	if (SmoothedFrameTime > 0.0f)
	{
		DrawText(FString::Printf(TEXT("%.0f fps"), 1.0f / SmoothedFrameTime), Muted, Canvas->ClipX - 430.0f * S, Canvas->ClipY - 58.0f * S, Small, 1.0f * S);
	}
}
