#include "TrampilotWeather.h"

#include "Trampilot.h"
#include "TrampilotRoute.h"

#include "Components/DirectionalLightComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/SkyLightComponent.h"
#include "Engine/SkyLight.h"
#include "Components/VolumetricCloudComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/DirectionalLight.h"
#include "Engine/ExponentialHeightFog.h"
#include "Engine/PostProcessVolume.h"
#include "EngineUtils.h"
#include "HttpModule.h"
#include "Interfaces/IHttpResponse.h"
#include "Kismet/GameplayStatics.h"
#include "Kismet/KismetMaterialLibrary.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/MaterialParameterCollection.h"
#include "ProceduralMeshComponent.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

namespace
{
	const TCHAR* UserAgent = TEXT("Trampilot-prototype/0.1");

	// Night light levels, relative to the level's sun (which is not in physical units).
	constexpr float MoonStrength = 0.012f;
	constexpr float WindowGlow = 0.022f;

	float Ease(float From, float To, float DeltaSeconds, float Seconds)
	{
		return FMath::Lerp(From, To, FMath::Clamp(DeltaSeconds / Seconds, 0.0f, 1.0f));
	}

	/** WMO weather code as used by Open-Meteo. */
	FString DescribeCode(int32 Code, float CloudCover)
	{
		if (Code == 0) { return TEXT("clear"); }
		if (Code == 1) { return TEXT("mostly clear"); }
		if (Code == 2) { return TEXT("partly cloudy"); }
		if (Code == 3) { return TEXT("overcast"); }
		if (Code == 45 || Code == 48) { return TEXT("fog"); }
		if (Code >= 51 && Code <= 57) { return TEXT("drizzle"); }
		if (Code >= 61 && Code <= 67) { return TEXT("rain"); }
		if (Code >= 71 && Code <= 77) { return TEXT("snow"); }
		if (Code >= 80 && Code <= 82) { return TEXT("showers"); }
		if (Code == 85 || Code == 86) { return TEXT("snow showers"); }
		if (Code >= 95) { return TEXT("thunderstorm"); }
		return CloudCover > 0.8f ? TEXT("overcast") : CloudCover > 0.4f ? TEXT("cloudy") : TEXT("fair");
	}
}

ATrampilotWeather::ATrampilotWeather()
{
	PrimaryActorTick.bCanEverTick = true;
	SceneRoot = CreateDefaultSubobject<USceneComponent>(TEXT("Root"));
	RootComponent = SceneRoot;
}

void ATrampilotWeather::BeginPlay()
{
	Super::BeginPlay();
	FindSceneActors();
	BuildRain();
	WeatherCollection = LoadObject<UMaterialParameterCollection>(nullptr, TEXT("/Game/Materials/MPC_Weather.MPC_Weather"), nullptr, LOAD_NoWarn | LOAD_Quiet);

	for (TActorIterator<ATrampilotRoute> It(GetWorld()); It; ++It)
	{
		Route = *It;
		Latitude = It->GetLatitude();
		Longitude = It->GetLongitude();
		break;
	}
	if (Sun.IsValid())
	{
		LevelSunRotation = Sun->GetActorRotation();
		SunElevation = -LevelSunRotation.Pitch;   // the level's fixed afternoon sun
	}

	FString Requested;
	if (FParse::Value(FCommandLine::Get(), TEXT("Weather="), Requested))
	{
		bUseLiveWeather = Requested.Equals(TEXT("live"), ESearchCase::IgnoreCase);
		if (!bUseLiveWeather)
		{
			Preset = Requested;
		}
	}
	bUseRealTime |= FParse::Param(FCommandLine::Get(), TEXT("RealTime"));
	if (FParse::Param(FCommandLine::Get(), TEXT("FixedSun")))
	{
		bUseRealTime = false;
	}
	FString Season;
	if (FParse::Value(FCommandLine::Get(), TEXT("Season="), Season))
	{
		SeasonDay = Season.Equals(TEXT("spring"), ESearchCase::IgnoreCase) ? 110 : Season.Equals(TEXT("summer"), ESearchCase::IgnoreCase) ? 190
			: Season.Equals(TEXT("autumn"), ESearchCase::IgnoreCase) ? 295 : Season.Equals(TEXT("winter"), ESearchCase::IgnoreCase) ? 20 : -1;
	}
	FString Time;
	if (FParse::Value(FCommandLine::Get(), TEXT("Time="), Time))
	{
		FString HoursText, MinutesText;
		if (!Time.Split(TEXT(":"), &HoursText, &MinutesText))
		{
			HoursText = Time;
		}
		FixedLocalHours = FMath::Clamp(FCString::Atod(*HoursText) + FCString::Atod(*MinutesText) / 60.0, 0.0, 24.0);
		bFixedTime = true;
		bUseRealTime = false;
	}
	bStartedWithRealTime = bUseRealTime;
	bStartedWithFixedTime = bFixedTime;
	StartedLocalHours = FixedLocalHours;

	ApplyPreset(Preset);
	if (bUseLiveWeather)
	{
		RequestLiveWeather();
	}
}

void ATrampilotWeather::FindSceneActors()
{
	for (TActorIterator<ADirectionalLight> It(GetWorld()); It; ++It)
	{
		Sun = *It;
		if (const ULightComponent* Light = It->GetLightComponent())
		{
			BaseSunIntensity = Light->Intensity;
		}
		break;
	}
	for (TActorIterator<AVolumetricCloud> It(GetWorld()); It; ++It)
	{
		Clouds = *It;
		if (UVolumetricCloudComponent* Component = It->FindComponentByClass<UVolumetricCloudComponent>())
		{
			if (UMaterialInterface* Material = Component->GetMaterial())
			{
				CloudMaterial = UMaterialInstanceDynamic::Create(Material, this);
				Component->SetMaterial(CloudMaterial);
			}
		}
		break;
	}
	for (TActorIterator<AExponentialHeightFog> It(GetWorld()); It; ++It)
	{
		Fog = *It;
		break;
	}
	for (TActorIterator<APostProcessVolume> It(GetWorld()); It; ++It)
	{
		if (It->bUnbound)
		{
			PostProcess = *It;
			break;
		}
	}
	if (!PostProcess.IsValid())
	{
		FActorSpawnParameters Params;
		Params.ObjectFlags |= RF_Transient;
		PostProcess = GetWorld()->SpawnActor<APostProcessVolume>(FVector::ZeroVector, FRotator::ZeroRotator, Params);
		if (PostProcess.IsValid())
		{
			PostProcess->bUnbound = true;
		}
	}
	for (TActorIterator<ASkyLight> It(GetWorld()); It; ++It)
	{
		SkyLightActor = *It;
		if (const USkyLightComponent* Light = It->GetLightComponent())
		{
			BaseSkyIntensity = Light->Intensity;
		}
		break;
	}
}

void ATrampilotWeather::BuildRain()
{
	UMaterialInterface* Base = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Materials/M_Rain.M_Rain"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	if (!Base)
	{
		return;   // created by Tools/setup-graphics.py
	}
	RainMaterial = UMaterialInstanceDynamic::Create(Base, this);

	// Two upright cylinders around the camera carry scrolling streaks: cheap rain that works on any GPU.
	RainMesh = NewObject<UProceduralMeshComponent>(this, TEXT("Rain"));
	RainMesh->SetupAttachment(SceneRoot);
	RainMesh->SetUsingAbsoluteLocation(true);
	RainMesh->SetUsingAbsoluteRotation(true);
	RainMesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
	RainMesh->SetCastShadow(false);

	TArray<FVector> Vertices;
	TArray<int32> Triangles;
	TArray<FVector> Normals;
	TArray<FVector2D> UVs;
	constexpr int32 Sides = 24;
	int32 Layer = 0;
	for (const double Radius : { 350.0, 800.0, 1600.0 })
	{
		const double Height = Radius * 2.2;
		for (int32 i = 0; i <= Sides; ++i)
		{
			const double Angle = 2.0 * UE_DOUBLE_PI * i / Sides;
			const FVector Direction(FMath::Cos(Angle), FMath::Sin(Angle), 0.0);
			// one texture repeat per half metre of circumference: a noise texel is a streak under 1 cm wide
			const double U = double(i) / Sides * FMath::RoundToDouble(Radius / 8.0) + Layer * 0.37;
			Vertices.Add(Direction * Radius + FVector(0, 0, -Height * 0.4));
			Vertices.Add(Direction * Radius + FVector(0, 0, Height * 0.6));
			Normals.Add(-Direction);
			Normals.Add(-Direction);
			UVs.Emplace(U, Height / 900.0);
			UVs.Emplace(U, 0.0);
		}
		const int32 Base0 = Layer * (Sides + 1) * 2;
		for (int32 i = 0; i < Sides; ++i)
		{
			const int32 A = Base0 + i * 2;
			Triangles.Append({ A, A + 1, A + 2, A + 1, A + 3, A + 2 });
		}
		++Layer;
	}
	RainMesh->CreateMeshSection(0, Vertices, Triangles, Normals, UVs, TArray<FColor>(), TArray<FProcMeshTangent>(), false);
	RainMesh->SetMaterial(0, RainMaterial);
	RainMesh->RegisterComponent();
	RainMesh->SetVisibility(false);
}

void ATrampilotWeather::ApplyPreset(const FString& Name)
{
	FTramWeatherState State;
	if (Name.Equals(TEXT("clear"), ESearchCase::IgnoreCase))
	{
		State.CloudCover = 0.05f;
		State.VisibilityM = 40000.0f;
		State.TemperatureC = 24.0f;
	}
	else if (Name.Equals(TEXT("overcast"), ESearchCase::IgnoreCase))
	{
		State.CloudCover = 1.0f;
		State.VisibilityM = 12000.0f;
		State.TemperatureC = 9.0f;
	}
	else if (Name.Equals(TEXT("rain"), ESearchCase::IgnoreCase))
	{
		State.CloudCover = 1.0f;
		State.RainMmPerHour = 4.0f;
		State.VisibilityM = 6000.0f;
		State.TemperatureC = 11.0f;
		State.WindKmh = 18.0f;
	}
	else if (Name.Equals(TEXT("storm"), ESearchCase::IgnoreCase))
	{
		State.CloudCover = 1.0f;
		State.RainMmPerHour = 18.0f;
		State.VisibilityM = 2500.0f;
		State.TemperatureC = 16.0f;
		State.WindKmh = 45.0f;
		State.GustKmh = 80.0f;
	}
	else if (Name.Equals(TEXT("snow"), ESearchCase::IgnoreCase))
	{
		State.CloudCover = 1.0f;
		State.SnowCmPerHour = 1.5f;
		State.VisibilityM = 1500.0f;
		State.TemperatureC = -1.0f;
		State.WindKmh = 6.0f;
		State.HumidityPct = 92.0f;
		SnowCover = 0.9f;      // it has been snowing for a while
	}
	else if (Name.Equals(TEXT("fog"), ESearchCase::IgnoreCase))
	{
		State.CloudCover = 1.0f;
		State.VisibilityM = 180.0f;
		State.TemperatureC = 3.0f;
		State.WindKmh = 2.0f;
		State.HumidityPct = 99.0f;
	}
	Target = State;
}

void ATrampilotWeather::RequestLiveWeather()
{
	NextRefresh = GetWorld()->GetTimeSeconds() + RefreshMinutes * 60.0;

	// Forecast-model values for exactly this place: cloud cover, visibility, weather type.
	const FString ForecastUrl = FString::Printf(
		TEXT("https://api.open-meteo.com/v1/forecast?latitude=%.3f&longitude=%.3f&current=temperature_2m,relative_humidity_2m,precipitation,snowfall,weather_code,cloud_cover,wind_speed_10m,wind_direction_10m,wind_gusts_10m,visibility&timezone=Europe%%2FZurich"),
		Latitude, Longitude);
	TSharedRef<IHttpRequest, ESPMode::ThreadSafe> Forecast = FHttpModule::Get().CreateRequest();
	Forecast->SetURL(ForecastUrl);
	Forecast->SetVerb(TEXT("GET"));
	Forecast->SetHeader(TEXT("User-Agent"), UserAgent);
	Forecast->OnProcessRequestComplete().BindUObject(this, &ATrampilotWeather::OnForecast);
	Forecast->ProcessRequest();

	// Measurements of the last hours at the MeteoSwiss station Zürich/Fluntern, 10-minute values.
	TSharedRef<IHttpRequest, ESPMode::ThreadSafe> Measurement = FHttpModule::Get().CreateRequest();
	Measurement->SetURL(TEXT("https://data.geo.admin.ch/ch.meteoschweiz.ogd-smn/sma/ogd-smn_sma_t_now.csv"));
	Measurement->SetVerb(TEXT("GET"));
	Measurement->SetHeader(TEXT("User-Agent"), UserAgent);
	Measurement->OnProcessRequestComplete().BindUObject(this, &ATrampilotWeather::OnMeasurement);
	Measurement->ProcessRequest();
}

void ATrampilotWeather::OnForecast(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSucceeded)
{
	if (!bSucceeded || !Response.IsValid() || Response->GetResponseCode() != 200)
	{
		UE_LOG(LogTrampilot, Warning, TEXT("Weather: Open-Meteo is not reachable, keeping the current weather."));
		return;
	}
	TSharedPtr<FJsonObject> Root;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Response->GetContentAsString());
	const TSharedPtr<FJsonObject>* Now = nullptr;
	if (!FJsonSerializer::Deserialize(Reader, Root) || !Root.IsValid() || !Root->TryGetObjectField(TEXT("current"), Now) || !Now)
	{
		UE_LOG(LogTrampilot, Warning, TEXT("Weather: unexpected answer from Open-Meteo."));
		return;
	}
	double Value = 0.0;
	double Interval = 900.0;
	(*Now)->TryGetNumberField(TEXT("interval"), Interval);
	const double PerHour = Interval > 0.0 ? 3600.0 / Interval : 4.0;
	if ((*Now)->TryGetNumberField(TEXT("cloud_cover"), Value)) { Target.CloudCover = float(Value / 100.0); }
	if ((*Now)->TryGetNumberField(TEXT("visibility"), Value)) { Target.VisibilityM = float(Value); }
	if ((*Now)->TryGetNumberField(TEXT("snowfall"), Value)) { Target.SnowCmPerHour = float(Value * PerHour); }
	(*Now)->TryGetNumberField(TEXT("weather_code"), WeatherCode);
	if (!bHaveMeasurement)
	{
		// The station values are preferred; use the model until they arrive.
		if ((*Now)->TryGetNumberField(TEXT("temperature_2m"), Value)) { Target.TemperatureC = float(Value); }
		if ((*Now)->TryGetNumberField(TEXT("precipitation"), Value)) { Target.RainMmPerHour = float(Value * PerHour); }
		if ((*Now)->TryGetNumberField(TEXT("wind_speed_10m"), Value)) { Target.WindKmh = float(Value); }
		if ((*Now)->TryGetNumberField(TEXT("wind_gusts_10m"), Value)) { Target.GustKmh = float(Value); }
		if ((*Now)->TryGetNumberField(TEXT("wind_direction_10m"), Value)) { Target.WindDirectionDeg = float(Value); }
		if ((*Now)->TryGetNumberField(TEXT("relative_humidity_2m"), Value)) { Target.HumidityPct = float(Value); }
	}
	bHaveForecast = true;
	UE_LOG(LogTrampilot, Log, TEXT("Weather (Open-Meteo): cloud cover %.0f%%, visibility %.0f m, code %d"),
		Target.CloudCover * 100.0f, Target.VisibilityM, WeatherCode);
}

void ATrampilotWeather::OnMeasurement(FHttpRequestPtr Request, FHttpResponsePtr Response, bool bSucceeded)
{
	if (!bSucceeded || !Response.IsValid() || Response->GetResponseCode() != 200)
	{
		UE_LOG(LogTrampilot, Warning, TEXT("Weather: MeteoSwiss is not reachable, keeping the current weather."));
		return;
	}
	TArray<FString> Lines;
	Response->GetContentAsString().ParseIntoArrayLines(Lines, true);
	if (Lines.Num() < 2)
	{
		return;
	}
	TArray<FString> Header, Row;
	Lines[0].ParseIntoArray(Header, TEXT(";"), false);
	Lines.Last().ParseIntoArray(Row, TEXT(";"), false);
	auto Read = [&Header, &Row](const TCHAR* Column, float& Out)
	{
		const int32 Index = Header.IndexOfByKey(FString(Column));
		if (Row.IsValidIndex(Index) && !Row[Index].IsEmpty() && Row[Index].IsNumeric())
		{
			Out = FCString::Atof(*Row[Index]);
			return true;
		}
		return false;
	};
	float Value = 0.0f;
	if (Read(TEXT("tre200s0"), Value)) { Target.TemperatureC = Value; }
	if (Read(TEXT("rre150z0"), Value)) { Target.RainMmPerHour = Value * 6.0f; }       // 10-minute sum
	if (Read(TEXT("fkl010z0"), Value)) { Target.WindKmh = Value * 3.6f; }            // m/s
	if (Read(TEXT("fkl010z1"), Value)) { Target.GustKmh = Value * 3.6f; }
	if (Read(TEXT("dkl010z0"), Value)) { Target.WindDirectionDeg = Value; }
	if (Read(TEXT("ure200s0"), Value)) { Target.HumidityPct = Value; }
	const int32 TimeIndex = Header.IndexOfByKey(FString(TEXT("reference_timestamp")));
	MeasuredAt = Row.IsValidIndex(TimeIndex) ? Row[TimeIndex] + TEXT(" UTC") : FString();
	if (Target.TemperatureC < 0.5f && Target.RainMmPerHour > 0.0f && Target.SnowCmPerHour > 0.0f)
	{
		Target.RainMmPerHour = 0.0f;   // it is snowing, not raining
	}
	bHaveMeasurement = true;
	UE_LOG(LogTrampilot, Log, TEXT("Weather (MeteoSwiss Zürich/Fluntern, %s): %.1f C, rain %.1f mm/h, wind %.0f km/h"),
		*MeasuredAt, Target.TemperatureC, Target.RainMmPerHour, Target.WindKmh);
}

FString ATrampilotWeather::GetSummary() const
{
	FString Text = FString::Printf(TEXT("%s: %.0f C, %s"),
		IsLive() ? TEXT("Zurich now") : TEXT("Weather"),
		Current.TemperatureC, *DescribeCode(IsLive() ? WeatherCode : -1, Current.CloudCover));
	if (Current.RainMmPerHour >= 0.1f)
	{
		Text += FString::Printf(TEXT(", rain %.1f mm/h"), Current.RainMmPerHour);
	}
	if (Current.VisibilityM < 1500.0f)
	{
		Text += FString::Printf(TEXT(", visibility %.0f m"), Current.VisibilityM);
	}
	Text += FString::Printf(TEXT(", wind %.0f km/h"), Current.WindKmh);
	if (IsLive())
	{
		Text += bHaveMeasurement ? TEXT("  (MeteoSwiss, Open-Meteo)") : TEXT("  (Open-Meteo)");
	}
	return Text;
}

void ATrampilotWeather::Tick(float DeltaSeconds)
{
	Super::Tick(DeltaSeconds);
	if (bUseLiveWeather && GetWorld()->GetTimeSeconds() >= NextRefresh && NextRefresh > 0.0)
	{
		RequestLiveWeather();
	}
	Apply(DeltaSeconds);
}

void ATrampilotWeather::Apply(float DeltaSeconds)
{
	// Ease towards the target so that a refresh never pops.
	const float Seconds = bFirstApply ? 0.0001f : 6.0f;
	bFirstApply = false;
	Current.TemperatureC = Ease(Current.TemperatureC, Target.TemperatureC, DeltaSeconds, Seconds);
	Current.CloudCover = Ease(Current.CloudCover, Target.CloudCover, DeltaSeconds, Seconds);
	Current.RainMmPerHour = Ease(Current.RainMmPerHour, Target.RainMmPerHour, DeltaSeconds, Seconds);
	Current.SnowCmPerHour = Ease(Current.SnowCmPerHour, Target.SnowCmPerHour, DeltaSeconds, Seconds);
	Current.WindKmh = Ease(Current.WindKmh, Target.WindKmh, DeltaSeconds, Seconds);
	Current.GustKmh = Ease(Current.GustKmh, Target.GustKmh, DeltaSeconds, Seconds);
	Current.VisibilityM = Ease(Current.VisibilityM, Target.VisibilityM, DeltaSeconds, Seconds);
	Current.HumidityPct = Ease(Current.HumidityPct, Target.HumidityPct, DeltaSeconds, Seconds);
	Current.WindDirectionDeg = Target.WindDirectionDeg;

	const float Cloud = FMath::Clamp(Current.CloudCover, 0.0f, 1.0f);
	const float Rain = FMath::Clamp(Current.RainMmPerHour / 8.0f, 0.0f, 1.0f);   // 8 mm/h is heavy rain
	const float Overcast = FMath::SmoothStep(0.45f, 1.0f, Cloud);

	if (CloudMaterial)
	{
		// The engine's cloud material: positive coverage adds clouds, negative clears the sky.
		CloudMaterial->SetScalarParameterValue(TEXT("Cloud_GlobalCoverage"), FMath::Lerp(-0.75f, 0.3f, Cloud));
		CloudMaterial->SetScalarParameterValue(TEXT("Cloud_GlobalDensity"), FMath::Lerp(0.7f, 1.0f, FMath::Max(Cloud, Rain)));
		CloudMaterial->SetScalarParameterValue(TEXT("StormClouds"), Rain * 0.6f);
	}
	if (Sun.IsValid())
	{
		if (bUseRealTime || bFixedTime)
		{
			ApplySunPosition();
		}
		if (ULightComponent* Light = Sun->GetLightComponent())
		{
			// The cloud layer already shades the sun; this only takes the edge off what still gets through.
			Light->SetIntensity(BaseSunIntensity * FMath::Lerp(1.0f, 0.5f, Overcast) * SunStrength);
			const FLinearColor DayColour = FMath::Lerp(FLinearColor(1.0f, 0.96f, 0.9f), FLinearColor(0.85f, 0.9f, 1.0f), Overcast);
			Light->SetLightColor(bMoon ? FLinearColor(0.62f, 0.74f, 1.0f) : DayColour);
		}
	}
	// Lights come on around sunset; six degrees below the horizon it is night.
	Night = 1.0f - FMath::SmoothStep(-6.0f, 1.5f, float(SunElevation));
	// The street lamps and the lights in the flats come on by brightness, not by the clock: under heavy cloud
	// and rain the evening comes early, up to an hour before sunset in winter.
	const float Gloom = FMath::Max(Overcast, Rain) * (1.0f - FMath::SmoothStep(1.5f, 12.0f, float(SunElevation)));
	Night = FMath::Max(Night, 0.85f * Gloom);
	if (Route.IsValid())
	{
		const APlayerCameraManager* Camera = UGameplayStatics::GetPlayerCameraManager(this, 0);
		Route->SetNight(Night, Camera ? Camera->GetCameraLocation() : FVector::ZeroVector);
		DepartureClock -= DeltaSeconds;
		if (DepartureClock <= 0.0f)
		{
			DepartureClock = 5.0f;
			Route->UpdateDepartures(GetWorld()->GetTimeSeconds());
		}
	}
	if (SkyLightActor.IsValid())
	{
		if (USkyLightComponent* Light = SkyLightActor->GetLightComponent())
		{
			// An overcast sky is a bright, even dome: more ambient light, fewer shadows.
			Light->SetIntensity(BaseSkyIntensity * FMath::Lerp(1.0f, 2.2f, Overcast));
		}
	}
	if (PostProcess.IsValid())
	{
		// Without direct sun everything is lit by the blue sky. The eye (and a camera) white-balances that
		// away and sees grey, so do the same and take some colour out.
		FPostProcessSettings& Settings = PostProcess->Settings;
		Settings.bOverride_WhiteTemp = true;
		Settings.WhiteTemp = FMath::Lerp(6500.0f, 10500.0f, Overcast);
		Settings.bOverride_ColorSaturation = true;
		const float Saturation = FMath::Lerp(1.0f, 0.7f, Overcast);
		Settings.ColorSaturation = FVector4(Saturation, Saturation, Saturation, 1.0f);
		// The eye sees no lens flares: the green and white hexagons round the sun gave away the camera.
		Settings.bOverride_LensFlareIntensity = true;
		Settings.LensFlareIntensity = 0.0f;
	}
	if (Fog.IsValid())
	{
		if (UExponentialHeightFogComponent* Component = Fog->GetComponent())
		{
			// Unreal's fog fades light by 2^(-density/1000 per cm); "visibility" is where 2% contrast is left.
			const float Visibility = FMath::Max(60.0f, Current.VisibilityM / (1.0f + Rain * 2.0f));
			Component->SetFogDensity(FMath::Clamp(56.4f / Visibility, 0.0015f, 0.9f));
		}
	}
	if (WeatherCollection)
	{
		UKismetMaterialLibrary::SetScalarParameterValue(this, WeatherCollection, TEXT("Wetness"),
			FMath::Clamp(Current.RainMmPerHour / 1.5f, 0.0f, 1.0f));
		// How bright lit windows are, in the same arbitrary units as the sun of this level.
		UKismetMaterialLibrary::SetScalarParameterValue(this, WeatherCollection, TEXT("WindowLight"), Night * WindowGlow);
		// Season of the trees: buds open through April, the leaves turn from mid September and are down by December.
		const float Day = float(ShownDayOfYear());
		const float Leaves = Day < 200.0f ? FMath::SmoothStep(95.0f, 125.0f, Day) : 1.0f - FMath::SmoothStep(290.0f, 335.0f, Day);
		UKismetMaterialLibrary::SetScalarParameterValue(this, WeatherCollection, TEXT("LeafAmount"), Leaves);
		UKismetMaterialLibrary::SetScalarParameterValue(this, WeatherCollection, TEXT("Autumn"), Day < 200.0f ? 0.0f : FMath::SmoothStep(255.0f, 300.0f, Day));
	}
	// Snow builds up while it snows (a centimetre covers the ground) and melts away above freezing.
	{
		const float Dt = GetWorld() ? GetWorld()->GetDeltaSeconds() : 0.0f;
		if (Current.SnowCmPerHour > 0.05f && Current.TemperatureC < 1.5f)
		{
			SnowCover = FMath::Min(1.0f, SnowCover + Current.SnowCmPerHour / 3600.0f * Dt);
		}
		else if (Current.TemperatureC > 1.0f)
		{
			SnowCover = FMath::Max(0.0f, SnowCover - (Current.TemperatureC - 1.0f) / 3600.0f * Dt * (1.0f + Current.RainMmPerHour));
		}
		if (WeatherCollection)
		{
			UKismetMaterialLibrary::SetScalarParameterValue(this, WeatherCollection, TEXT("Snow"), SnowCover);
		}
	}
	if (RainMesh && RainMaterial)
	{
		const bool bSnowing = Current.SnowCmPerHour > 0.05f && Current.TemperatureC < 1.5f;
		const bool bRaining = Current.RainMmPerHour > 0.05f || bSnowing;
		RainMesh->SetVisibility(bRaining);
		RainMaterial->SetScalarParameterValue(TEXT("Snow"), bSnowing ? 1.0f : 0.0f);
		if (bRaining)
		{
			if (const APlayerCameraManager* Camera = UGameplayStatics::GetPlayerCameraManager(this, 0))
			{
				RainMesh->SetWorldLocation(Camera->GetCameraLocation());
			}
			RainMaterial->SetScalarParameterValue(TEXT("Intensity"), bSnowing ? FMath::Clamp(0.4f + Current.SnowCmPerHour / 3.0f, 0.4f, 1.0f) : FMath::Lerp(0.25f, 1.0f, Rain));
			RainMaterial->SetScalarParameterValue(TEXT("Slant"), FMath::Clamp(Current.WindKmh / 60.0f, 0.0f, 1.0f));
		}
	}
}

FTimespan ATrampilotWeather::SeasonShift() const
{
	return SeasonDay < 0 ? FTimespan::Zero() : FTimespan::FromDays(double(SeasonDay - FDateTime::Now().GetDayOfYear()));
}

int32 ATrampilotWeather::ShownDayOfYear() const
{
	return SeasonDay < 0 ? FDateTime::Now().GetDayOfYear() : SeasonDay;
}

FString ATrampilotWeather::CycleTimeOfDay()
{
	TimeStep = (TimeStep + 1) % 4;
	if (TimeStep == 1)
	{
		bUseRealTime = false;
		bFixedTime = true;
		FixedLocalHours = 13.0;
		return TEXT("midday (13:00)");
	}
	if (TimeStep == 0)
	{
		// back to how the game was started
		bUseRealTime = bStartedWithRealTime;
		bFixedTime = bStartedWithFixedTime;
		FixedLocalHours = StartedLocalHours;
		if (!bUseRealTime && !bFixedTime && Sun.IsValid())
		{
			Sun->SetActorRotation(LevelSunRotation);
			SunElevation = -LevelSunRotation.Pitch;
			SunStrength = 1.0f;
			bMoon = false;
		}
		return bUseRealTime ? TEXT("now") : bFixedTime ? FString::Printf(TEXT("%02d:%02d"), int32(FixedLocalHours), int32(FMath::Frac(FixedLocalHours) * 60.0)) : TEXT("afternoon");
	}
	// Dusk: today's first moment after noon with the sun three degrees below the horizon. Night: three hours later.
	const FDateTime Local = FDateTime::Now();
	const FTimespan Zone = Local - FDateTime::UtcNow();
	double Dusk = 18.0;
	for (double Hours = 12.0; Hours < 24.0; Hours += 1.0 / 12.0)
	{
		double Elevation = 0.0, Azimuth = 0.0;
		SolarPosition(Local.GetDate() + FTimespan::FromHours(Hours) - Zone + SeasonShift(), Elevation, Azimuth);
		if (Elevation < -3.0)
		{
			Dusk = Hours;
			break;
		}
	}
	bUseRealTime = false;
	bFixedTime = true;
	FixedLocalHours = TimeStep == 2 ? Dusk : FMath::Min(Dusk + 3.0, 23.9);
	return FString::Printf(TEXT("%s (%02d:%02d)"), TimeStep == 2 ? TEXT("dusk") : TEXT("night"), int32(FixedLocalHours), int32(FMath::Frac(FixedLocalHours) * 60.0));
}

void ATrampilotWeather::SolarPosition(const FDateTime& Utc, double& OutElevation, double& OutAzimuth) const
{
	// NOAA short formulas; good to a fraction of a degree, which is plenty for lighting.
	const double DayOfYear = Utc.GetDayOfYear();
	const double Hours = Utc.GetHour() + Utc.GetMinute() / 60.0 + Utc.GetSecond() / 3600.0;
	const double Gamma = 2.0 * UE_DOUBLE_PI / 365.0 * (DayOfYear - 1.0 + (Hours - 12.0) / 24.0);
	const double EquationOfTime = 229.18 * (0.000075 + 0.001868 * FMath::Cos(Gamma) - 0.032077 * FMath::Sin(Gamma)
		- 0.014615 * FMath::Cos(2.0 * Gamma) - 0.040849 * FMath::Sin(2.0 * Gamma));
	const double Declination = 0.006918 - 0.399912 * FMath::Cos(Gamma) + 0.070257 * FMath::Sin(Gamma)
		- 0.006758 * FMath::Cos(2.0 * Gamma) + 0.000907 * FMath::Sin(2.0 * Gamma)
		- 0.002697 * FMath::Cos(3.0 * Gamma) + 0.00148 * FMath::Sin(3.0 * Gamma);
	const double SolarMinutes = Hours * 60.0 + EquationOfTime + 4.0 * Longitude;
	const double HourAngle = FMath::DegreesToRadians(SolarMinutes / 4.0 - 180.0);
	const double Lat = FMath::DegreesToRadians(Latitude);
	const double CosZenith = FMath::Sin(Lat) * FMath::Sin(Declination) + FMath::Cos(Lat) * FMath::Cos(Declination) * FMath::Cos(HourAngle);
	OutElevation = FMath::RadiansToDegrees(FMath::Asin(FMath::Clamp(CosZenith, -1.0, 1.0)));
	OutAzimuth = FMath::RadiansToDegrees(FMath::Atan2(FMath::Sin(HourAngle),
		FMath::Cos(HourAngle) * FMath::Sin(Lat) - FMath::Tan(Declination) * FMath::Cos(Lat))) + 180.0;
}

void ATrampilotWeather::ApplySunPosition()
{
	FDateTime Utc = FDateTime::UtcNow();
	if (bFixedTime)
	{
		// Today at the given local time. The computer's time zone stands in for Zurich's.
		const FDateTime Local = FDateTime::Now();
		Utc = Local.GetDate() + FTimespan::FromHours(FixedLocalHours) - (Local - Utc);
	}
	double Elevation = 0.0, Azimuth = 0.0;
	SolarPosition(Utc + SeasonShift(), Elevation, Azimuth);
	// Light travels away from the sun. World: X = east, Y = south, so north = -Y; yaw 0 points east.
	const double TravelAzimuth = Azimuth + 180.0;
	const double Yaw = TravelAzimuth - 90.0;
	SunElevation = Elevation;
	// The sun keeps shining a little below the horizon: the atmosphere blocks its direct light there and turns
	// the rest into twilight. It fades out towards the end of civil twilight. Then the same light plays a faint
	// moon from the other side of the sky, so that the night is dark blue instead of black; it is swapped
	// while the light is off.
	bMoon = Elevation < -10.0;
	if (bMoon)
	{
		Sun->SetActorRotation(FRotator(-38.0, Yaw + 150.0, 0.0));
		SunStrength = MoonStrength * FMath::SmoothStep(10.0f, 14.0f, float(-Elevation));
	}
	else
	{
		Sun->SetActorRotation(FRotator(-Elevation, Yaw, 0.0));
		SunStrength = FMath::SmoothStep(-9.5f, -5.0f, float(Elevation));
	}
}
